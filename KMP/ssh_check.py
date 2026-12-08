#!/usr/bin/env python3
"""Detect an SSH server reachable from the network that still accepts a CFW default password.

The check is local: it reads /proc and /etc/shadow and hashes the known default passwords with
the salt of each account. It never tries to log in. The result says which accounts are exposed,
never the password itself, because the JSON goes into the diagnostic bundle.
"""

from __future__ import annotations

import argparse
import ctypes
import hashlib
import hmac
import json
import os
from pathlib import Path
import subprocess
import sys

# Default passwords documented by each CFW and confirmed on its image (portbench, 2026-12):
# ROCKNIX root/rocknix, AmberELEC root/amberelec, KNULLI root/linux, muOS root/root,
# ArkOS and dArkOS ark/ark. The account name is always tried too.
DEFAULT_PASSWORDS = (
    "root", "ark", "rocknix", "amberelec", "linux", "muos", "darkos", "knulli",
    "351elec", "jelos", "unofficialos", "archr", "emuelec", "batocera",
)
NO_LOGIN_SHELLS = ("nologin", "false", "sync", "shutdown", "halt")
SSH_SERVERS = ("sshd", "dropbear", "dropbearmulti")
CACHE_VERSION = 1


def _libcrypt():
    for name in ("libcrypt.so.1", "libcrypt.so.2", "libcrypt.so"):
        try:
            function = ctypes.CDLL(name).crypt
        except (OSError, AttributeError):
            continue
        function.restype = ctypes.c_char_p
        function.argtypes = (ctypes.c_char_p, ctypes.c_char_p)
        return function
    return None


class Hasher:
    """crypt(3) without the crypt module, which Python 3.13 removed.

    libcrypt (glibc or libxcrypt) understands every scheme a CFW uses, yescrypt included. The
    crypt module and `openssl passwd` remain fallbacks for systems without a loadable libcrypt.
    """

    def __init__(self):
        self.libcrypt = _libcrypt()
        self.module = None
        if self.libcrypt is None:
            try:
                import warnings
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore")
                    import crypt  # type: ignore
                self.module = crypt
            except ImportError:
                pass

    def hash(self, password: str, setting: str) -> str | None:
        if self.libcrypt is not None:
            result = self.libcrypt(password.encode(), setting.encode())
            return result.decode("ascii", "replace") if result else None
        if self.module is not None:
            try:
                return self.module.crypt(password, setting)
            except (OSError, ValueError):
                return None
        parts = setting.split("$")
        if len(parts) < 4 or parts[1] not in ("1", "5", "6") or parts[2].startswith("rounds="):
            return None
        try:
            result = subprocess.run(
                ["openssl", "passwd", "-" + parts[1], "-salt", parts[2], "-stdin"],
                input=password.encode(), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                timeout=10, check=False)
        except (OSError, subprocess.SubprocessError):
            return None
        return result.stdout.decode().strip() if result.returncode == 0 else None

    def matches(self, password: str, stored: str) -> bool | None:
        computed = self.hash(password, stored)
        if not computed or computed.startswith("*"):
            return None
        return hmac.compare_digest(computed, stored)


def login_shells(passwd: Path) -> dict:
    shells = {}
    try:
        for line in passwd.read_text(errors="replace").splitlines():
            fields = line.split(":")
            if len(fields) >= 7:
                shells[fields[0]] = fields[6]
    except OSError:
        pass
    return shells


def listening_ports(proc_net: Path = Path("/proc/net")) -> set[int]:
    """TCP ports in LISTEN on an address other than loopback."""
    ports = set()
    for name in ("tcp", "tcp6"):
        try:
            lines = (proc_net / name).read_text().splitlines()[1:]
        except OSError:
            continue
        for line in lines:
            fields = line.split()
            if len(fields) < 4 or fields[3] != "0A":
                continue
            address, _, port = fields[1].rpartition(":")
            if address in ("0100007F", "00000000000000000000000001000000"):
                continue
            if address.startswith("0000000000000000FFFF0000") and address.endswith("7F"):
                continue
            try:
                ports.add(int(port, 16))
            except ValueError:
                continue
    return ports


def ssh_processes(proc: Path = Path("/proc")) -> list[list[str]]:
    found = []
    try:
        entries = list(proc.iterdir())
    except OSError:
        return found
    for entry in entries:
        if not entry.name.isdigit():
            continue
        try:
            command = (entry / "cmdline").read_bytes().split(b"\0")
        except OSError:
            continue
        arguments = [part.decode("utf-8", "replace") for part in command if part]
        if not arguments:
            continue
        names = {os.path.basename(arguments[0])}
        if len(arguments) > 1:
            names.add(os.path.basename(arguments[1]))   # dropbearmulti dropbear ...
        names.add(arguments[0].split(":")[0])            # "sshd: /usr/sbin/sshd -D [listener]"
        if names & set(SSH_SERVERS):
            found.append(arguments)
    return found


def _dropbear_options(arguments: list[str]) -> dict:
    options = {"ports": set(), "password": True, "rootLogin": True, "rootPassword": True,
               "emptyPassword": False, "groups": []}
    index = 0
    while index < len(arguments):
        argument = arguments[index]
        following = arguments[index + 1] if index + 1 < len(arguments) else ""
        if argument == "-s":
            options["password"] = False
        elif argument == "-w":
            options["rootLogin"] = False
        elif argument == "-g":
            options["rootPassword"] = False
        elif argument == "-B":
            options["emptyPassword"] = True
        elif argument == "-p" and following:
            options["ports"].add(following.rsplit(":", 1)[-1])
            index += 1
        elif argument == "-G" and following:
            options["groups"] = following.split(",")
            index += 1
        index += 1
    options["ports"] = {int(port) for port in options["ports"] if port.isdigit()}
    return options


def sshd_options(config_files: list[Path]) -> dict:
    """The first value wins in sshd_config; Debian includes sshd_config.d before its own lines."""
    values: dict[str, str] = {}
    ports: set[int] = set()
    for path in config_files:
        try:
            lines = path.read_text(errors="replace").splitlines()
        except OSError:
            continue
        for line in lines:
            line = line.split("#", 1)[0].strip()
            if not line:
                continue
            if line.lower().startswith("match "):
                break                       # Match blocks only apply to some clients
            parts = line.split(None, 1)
            if len(parts) != 2:
                continue
            key, value = parts[0].lower(), parts[1].strip().lower()
            if key == "port" and value.isdigit():
                ports.add(int(value))
            values.setdefault(key, value)
    password = values.get("passwordauthentication", "yes") != "no" or \
        values.get("kbdinteractiveauthentication", values.get("challengeresponseauthentication", "no")) == "yes"
    root = values.get("permitrootlogin", "yes")
    return {"ports": ports or {22}, "password": password,
            "rootLogin": root != "no", "rootPassword": root in ("yes",),
            "emptyPassword": values.get("permitemptypasswords", "no") == "yes", "groups": []}


def sshd_config_files(root: Path = Path("/")) -> list[Path]:
    files = []
    for directory in (root / "etc/ssh/sshd_config.d", root / "storage/.cache/ssh/sshd_config.d"):
        try:
            files.extend(sorted(directory.glob("*.conf")))
        except OSError:
            pass
    files.extend([root / "etc/ssh/sshd_config", root / "storage/.cache/ssh/sshd_config"])
    return files


def group_members(group_file: Path, names: list[str]) -> set[str]:
    members = set()
    try:
        for line in group_file.read_text(errors="replace").splitlines():
            fields = line.split(":")
            if len(fields) >= 4 and fields[0] in names:
                members.update(filter(None, fields[3].split(",")))
                if fields[0] == "root":
                    members.add("root")
    except OSError:
        pass
    return members


def _cache_key(entries: list[tuple[str, str]]) -> str:
    digest = hashlib.sha256()
    for user, stored in entries:
        digest.update(user.encode() + b"\0" + stored.encode() + b"\0")
    return digest.hexdigest()


def default_accounts(entries: list[tuple[str, str]], hasher: Hasher,
                     cache_path: Path | None = None) -> tuple[list[str], list[str]]:
    """Return (accounts with a default password, accounts whose hash could not be computed).

    yescrypt costs hundreds of milliseconds per attempt on a console, so the answer is cached
    by a digest of the hashes and only recomputed after a password change.
    """
    key = _cache_key(entries)
    if cache_path is not None:
        try:
            cached = json.loads(cache_path.read_text())
            if cached.get("version") == CACHE_VERSION and cached.get("key") == key:
                return list(cached["defaults"]), list(cached["unknown"])
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            pass
    defaults, unknown = [], []
    for user, stored in entries:
        verdict = False
        for candidate in (user,) + DEFAULT_PASSWORDS:
            result = hasher.matches(candidate, stored)
            if result is None:
                verdict = None
                break
            if result:
                verdict = True
                break
        if verdict:
            defaults.append(user)
        elif verdict is None:
            unknown.append(user)
    if cache_path is not None:
        try:
            cache_path.parent.mkdir(parents=True, exist_ok=True)
            temporary = cache_path.with_suffix(".tmp")
            temporary.write_text(json.dumps({"version": CACHE_VERSION, "key": key,
                                             "defaults": defaults, "unknown": unknown}))
            os.chmod(temporary, 0o600)
            os.replace(temporary, cache_path)
        except OSError:
            pass
    return defaults, unknown


def check(root: Path = Path("/"), hasher: Hasher | None = None,
          cache_path: Path | None = None) -> dict:
    ports = listening_ports(root / "proc/net")
    processes = ssh_processes(root / "proc")
    server = None
    options = None
    for arguments in processes:
        if any("dropbear" in os.path.basename(part) for part in arguments[:2]):
            server, options = "dropbear", _dropbear_options(arguments)
            break
    if options is None:
        sshd = sshd_options(sshd_config_files(root))
        if processes or 22 in ports:
            # Sem processo, o sshd pode ser ativado por socket do systemd (ROCKNIX).
            server, options = "sshd", sshd
    result = {"listening": False, "server": server, "ports": [], "passwordLogin": None,
              "shadowReadable": None, "defaultAccounts": [], "unknownAccounts": [],
              "risk": "none"}
    if options is None:
        return result
    exposed = sorted(port for port in (options["ports"] or {22}) if port in ports)
    result["ports"] = exposed
    result["listening"] = bool(exposed)
    result["passwordLogin"] = options["password"]
    if not exposed or not options["password"]:
        return result

    shells = login_shells(root / "etc/passwd")
    allowed_groups = group_members(root / "etc/group", options["groups"]) if options["groups"] else None
    try:
        shadow = (root / "etc/shadow").read_text(errors="replace").splitlines()
        result["shadowReadable"] = True
    except OSError:
        result["shadowReadable"] = False
        result["risk"] = "unknown"
        return result

    entries = []
    for line in shadow:
        fields = line.split(":")
        if len(fields) < 2:
            continue
        user, stored = fields[0], fields[1]
        shell = shells.get(user, "/bin/sh")
        if os.path.basename(shell) in NO_LOGIN_SHELLS:
            continue
        if allowed_groups is not None and user not in allowed_groups:
            continue
        if user == "root" and not (options["rootLogin"] and options["rootPassword"]):
            continue
        if stored == "":
            if options["emptyPassword"]:
                result["defaultAccounts"].append(user)
            continue
        if stored.startswith(("!", "*")) or not stored.startswith("$"):
            continue
        entries.append((user, stored))

    defaults, unknown = default_accounts(entries, hasher or Hasher(), cache_path)
    result["defaultAccounts"] = sorted(set(result["defaultAccounts"]) | set(defaults))
    result["unknownAccounts"] = unknown
    if result["defaultAccounts"]:
        result["risk"] = "default_password"
    elif unknown:
        result["risk"] = "unknown"
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="grava o JSON aqui (troca atômica)")
    parser.add_argument("--cache", type=Path, help="cache do resultado por conta")
    parser.add_argument("--root", type=Path, default=Path("/"), help=argparse.SUPPRESS)
    arguments = parser.parse_args(argv)
    try:
        result = check(arguments.root, cache_path=arguments.cache)
    except Exception as error:  # nunca impedir o Client de abrir por causa do aviso
        result = {"listening": False, "risk": "error", "error": str(error)[:200]}
    text = json.dumps(result, sort_keys=True) + "\n"
    if arguments.output is None:
        sys.stdout.write(text)
        return 0
    arguments.output.parent.mkdir(parents=True, exist_ok=True)
    temporary = arguments.output.with_suffix(arguments.output.suffix + ".tmp")
    temporary.write_text(text)
    os.replace(temporary, arguments.output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
