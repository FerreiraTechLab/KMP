import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("ssh_check", ROOT / "KMP" / "ssh_check.py")
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)

HASHER = MODULE.Hasher()
TCP_HEADER = "  sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt   uid\n"


def sha512(password, salt="kmpteste"):
    value = HASHER.hash(password, "$6$" + salt + "$")
    if not value or not value.startswith("$6$"):
        raise unittest.SkipTest("crypt SHA-512 indisponível neste sistema")
    return value


class FakeSystem:
    """A root directory shaped like a CFW: /proc/net, /proc/<pid>, /etc."""

    def __init__(self, directory):
        self.root = Path(directory)
        (self.root / "proc/net").mkdir(parents=True)
        (self.root / "etc/ssh").mkdir(parents=True)
        self.listen([])
        self.write("etc/passwd", "root:x:0:0:root:/root:/bin/sh\n"
                                 "ark:x:1000:1000::/home/ark:/bin/bash\n"
                                 "nobody:x:65534:65534::/:/usr/sbin/nologin\n")
        self.write("etc/group", "root:x:0:\nwheel:x:10:ark\n")
        self.shadow({"root": "*", "ark": "*", "nobody": "*"})
        self.next_pid = 100

    def write(self, relative, text):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return path

    def listen(self, addresses, ipv6=()):
        lines = [f"   {index}: {address} 00000000:0000 0A 00000000:00000000 00:00000000 00000000     0\n"
                 for index, address in enumerate(addresses)]
        self.write("proc/net/tcp", TCP_HEADER + "".join(lines))
        lines6 = [f"   {index}: {address} 00000000000000000000000000000000:0000 0A 0 0 0 0 0\n"
                  for index, address in enumerate(ipv6)]
        self.write("proc/net/tcp6", TCP_HEADER + "".join(lines6))

    def process(self, *arguments):
        path = self.root / "proc" / str(self.next_pid) / "cmdline"
        path.parent.mkdir(parents=True)
        path.write_bytes(b"\0".join(part.encode() for part in arguments) + b"\0")
        self.next_pid += 1

    def shadow(self, accounts):
        self.write("etc/shadow", "".join(f"{user}:{value}:19000:0:99999:7:::\n"
                                         for user, value in accounts.items()))

    def check(self, **keywords):
        return MODULE.check(self.root, hasher=HASHER, **keywords)


class SshCheckTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.system = FakeSystem(self.temporary.name)

    def tearDown(self):
        self.temporary.cleanup()

    def test_no_ssh_server_is_not_a_risk(self):
        self.system.shadow({"root": sha512("root")})
        result = self.system.check()
        self.assertEqual(result["risk"], "none")
        self.assertFalse(result["listening"])

    def test_rocknix_socket_activated_sshd_with_default_password(self):
        # O ROCKNIX não deixa um sshd rodando: o systemd escuta na 22 e o cria por conexão.
        self.system.listen([], ipv6=["00000000000000000000000000000000:0016"])
        self.system.shadow({"root": sha512("rocknix")})
        result = self.system.check()
        self.assertEqual(result["risk"], "default_password")
        self.assertEqual(result["defaultAccounts"], ["root"])
        self.assertEqual(result["server"], "sshd")

    def test_changed_password_is_not_reported(self):
        self.system.listen(["00000000:0016"])
        self.system.process("/usr/sbin/sshd", "-D")
        self.system.shadow({"root": sha512("uma-senha-trocada")})
        result = self.system.check()
        self.assertEqual(result["risk"], "none")
        self.assertEqual(result["defaultAccounts"], [])

    def test_result_never_contains_the_password(self):
        self.system.listen(["00000000:0016"])
        self.system.shadow({"root": sha512("amberelec")})
        text = json.dumps(self.system.check())
        self.assertNotIn("amberelec", text)
        self.assertNotIn("$6$", text)

    def test_account_name_as_password(self):
        self.system.listen(["00000000:0016"])
        self.system.shadow({"root": "*", "ark": sha512("ark")})
        self.assertEqual(self.system.check()["defaultAccounts"], ["ark"])

    def test_loopback_only_server_is_not_exposed(self):
        self.system.listen(["0100007F:0016"], ipv6=["00000000000000000000000001000000:0016"])
        self.system.process("/usr/sbin/sshd", "-D")
        self.system.shadow({"root": sha512("root")})
        result = self.system.check()
        self.assertFalse(result["listening"])
        self.assertEqual(result["risk"], "none")

    def test_sshd_without_password_authentication(self):
        self.system.listen(["00000000:0016"])
        self.system.write("etc/ssh/sshd_config", "PasswordAuthentication no\nKbdInteractiveAuthentication no\n")
        self.system.shadow({"root": sha512("root")})
        result = self.system.check()
        self.assertFalse(result["passwordLogin"])
        self.assertEqual(result["risk"], "none")

    def test_sshd_config_d_overrides_main_file(self):
        self.system.listen(["00000000:0016"])
        self.system.write("etc/ssh/sshd_config.d/50-kmp.conf", "PasswordAuthentication no\n")
        self.system.write("etc/ssh/sshd_config", "PasswordAuthentication yes\n")
        self.system.shadow({"root": sha512("root")})
        self.assertEqual(self.system.check()["risk"], "none")

    def test_sshd_root_login_restrictions(self):
        self.system.listen(["00000000:0016"])
        self.system.write("etc/ssh/sshd_config", "PermitRootLogin prohibit-password\n")
        self.system.shadow({"root": sha512("root"), "ark": sha512("ark")})
        self.assertEqual(self.system.check()["defaultAccounts"], ["ark"])

    def test_sshd_on_custom_port(self):
        self.system.listen(["00000000:08AE"])          # 2222
        self.system.process("/usr/sbin/sshd", "-D")
        self.system.write("etc/ssh/sshd_config", "Port 2222\n")
        self.system.shadow({"root": sha512("root")})
        result = self.system.check()
        self.assertEqual(result["ports"], [2222])
        self.assertEqual(result["risk"], "default_password")

    def test_muos_dropbear_group_and_flags(self):
        self.system.listen(["00000000:0016"])
        self.system.process("/opt/muos/bin/aarch64/dropbearmulti", "dropbear", "-F", "-R",
                            "-G", "root", "-p", "22")
        self.system.shadow({"root": sha512("root"), "ark": sha512("ark")})
        result = self.system.check()
        self.assertEqual(result["server"], "dropbear")
        self.assertEqual(result["defaultAccounts"], ["root"])   # ark fora do grupo root

    def test_dropbear_without_passwords(self):
        self.system.listen(["00000000:0016"])
        self.system.process("/usr/sbin/dropbear", "-R", "-s")
        self.system.shadow({"root": sha512("linux")})
        self.assertEqual(self.system.check()["risk"], "none")

    def test_dropbear_root_without_password(self):
        self.system.listen(["00000000:0016"])
        self.system.process("/usr/sbin/dropbear", "-R", "-g")
        self.system.shadow({"root": sha512("linux")})
        self.assertEqual(self.system.check()["risk"], "none")

    def test_empty_password_counts_only_when_the_server_accepts_it(self):
        # O KNULLI tem a conta knulli sem senha, mas o Dropbear dele recusa senha vazia.
        self.system.write("etc/passwd", "root:x:0:0::/root:/bin/bash\nknulli:x:1000:1000::/:/bin/sh\n")
        self.system.listen(["00000000:0016"])
        self.system.process("/usr/sbin/dropbear", "-R")
        self.system.shadow({"root": sha512("trocada"), "knulli": ""})
        self.assertEqual(self.system.check()["risk"], "none")

        (self.system.root / "proc/100/cmdline").write_bytes(b"/usr/sbin/dropbear\0-R\0-B\0")
        self.assertEqual(self.system.check()["defaultAccounts"], ["knulli"])

    def test_nologin_accounts_are_ignored(self):
        self.system.listen(["00000000:0016"])
        self.system.shadow({"root": "*", "nobody": sha512("nobody")})
        self.assertEqual(self.system.check()["risk"], "none")

    def test_unreadable_shadow_is_unknown(self):
        if os.geteuid() == 0:
            self.skipTest("root lê o arquivo mesmo sem permissão")
        self.system.listen(["00000000:0016"])
        shadow = self.system.root / "etc/shadow"
        shadow.chmod(0)
        try:
            result = self.system.check()
        finally:
            shadow.chmod(0o600)
        self.assertFalse(result["shadowReadable"])
        self.assertEqual(result["risk"], "unknown")

    def test_unsupported_hash_is_unknown_not_safe(self):
        self.system.listen(["00000000:0016"])
        self.system.shadow({"root": "$kmpinexistente$abc$def"})
        self.assertEqual(self.system.check()["risk"], "unknown")

    def test_cache_skips_hashing_until_the_password_changes(self):
        self.system.listen(["00000000:0016"])
        self.system.shadow({"root": sha512("root")})
        cache = self.system.root / "cache/ssh.json"
        self.assertEqual(self.system.check(cache_path=cache)["risk"], "default_password")

        class Refuses:
            def matches(self, password, stored):
                raise AssertionError("não deveria recalcular")

        self.assertEqual(MODULE.check(self.system.root, hasher=Refuses(), cache_path=cache)["risk"],
                         "default_password")
        self.system.shadow({"root": sha512("trocada")})
        self.assertEqual(self.system.check(cache_path=cache)["risk"], "none")

    def test_openssl_fallback_without_libcrypt(self):
        stored = sha512("rocknix")
        fallback = MODULE.Hasher()
        fallback.libcrypt, fallback.module = None, None
        try:
            subprocess.run(["openssl", "version"], stdout=subprocess.DEVNULL, check=True)
        except (OSError, subprocess.CalledProcessError):
            self.skipTest("openssl indisponível")
        self.assertTrue(fallback.matches("rocknix", stored))
        self.assertFalse(fallback.matches("outra", stored))
        self.assertIsNone(fallback.matches("ark", "$y$j9T$abc$def"))

    def test_yescrypt_when_libcrypt_supports_it(self):
        # O dArkOS (Debian 13) guarda a senha do ark em yescrypt.
        stored = HASHER.hash("ark", "$y$j9T$kmpteste1234567890ab$")
        if not stored or not stored.startswith("$y$"):
            self.skipTest("libcrypt sem yescrypt")
        self.system.listen(["00000000:0016"])
        self.system.shadow({"root": "*", "ark": stored})
        self.assertEqual(self.system.check()["defaultAccounts"], ["ark"])

    def test_command_line_writes_json_and_never_fails(self):
        output = self.system.root / "out/ssh.json"
        completed = subprocess.run([sys.executable, str(ROOT / "KMP" / "ssh_check.py"),
                                    "--root", str(self.system.root), "--output", str(output)],
                                   check=False)
        self.assertEqual(completed.returncode, 0)
        self.assertEqual(json.loads(output.read_text())["risk"], "none")


if __name__ == "__main__":
    unittest.main()
