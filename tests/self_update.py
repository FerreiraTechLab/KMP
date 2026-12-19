import base64
import hashlib
import subprocess
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
import zipfile


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("self_update", ROOT / "KMP/self_update.py")
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


def make_key(directory):
    """Par Ed25519 de teste, no lugar da chave de releases (que fica fora do repositório)."""
    private, public = Path(directory) / "release.key", Path(directory) / "release.pub"
    subprocess.run(["openssl", "genpkey", "-algorithm", "ed25519", "-out", str(private)],
                   check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    subprocess.run(["openssl", "pkey", "-in", str(private), "-pubout", "-out", str(public)],
                   check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return private, public


def sign(private, data, directory):
    message, signature = Path(directory) / "message", Path(directory) / "message.sig"
    message.write_bytes(data)
    subprocess.run(["openssl", "pkeyutl", "-sign", "-rawin", "-inkey", str(private),
                    "-in", str(message), "-out", str(signature)], check=True)
    return base64.b64encode(signature.read_bytes()).decode()


class SelfUpdateTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.base = Path(self.temporary.name) / "ports"
        self.base.mkdir()
        (self.base / "KMP").mkdir()
        (self.base / "KMP/version.txt").write_text("1.0\n")
        (self.base / "KMP/game.love").write_text("old game")
        (self.base / "KMP/conf").mkdir()
        (self.base / "KMP/conf/state.json").write_text("save")
        (self.base / "KMP/diagnostics").mkdir()
        (self.base / "KMP/diagnostics/report.zip").write_text("report")
        (self.base / "KMP/peer.txt").write_text("192.168.0.1:6881")
        (self.base / "KMP.sh").write_text("#!/bin/sh\necho old\n")
        self.package = self.base / "KMP-v2.0.zip"
        with zipfile.ZipFile(self.package, "w") as archive:
            archive.writestr("KMP.sh", "#!/bin/sh\necho new\n")
            archive.writestr("KMP/version.txt", "2.0\n")
            archive.writestr("KMP/game.love", "new game")
            archive.writestr("KMP/self_update.py", "# updater")
            archive.writestr("KMP/new.txt", "new")
        self.item = {
            "id": "kmp-client", "version": "2.0", "infoHash": "a" * 40,
            "packageFile": self.package.name, "sizeBytes": self.package.stat().st_size,
            "packageSha256": hashlib.sha256(self.package.read_bytes()).hexdigest(),
            "install": {"portId": "kmp-client", "paths": ["KMP.sh", "KMP/"]},
        }
        self.keys = Path(self.temporary.name) / "keys"
        self.keys.mkdir()
        self.private_key, self.public_key = make_key(self.keys)
        self.sign_item()

    def sign_item(self, private=None):
        self.item["releaseSignature"] = sign(private or self.private_key,
                                             MODULE.release_statement(self.item), self.keys)

    def tearDown(self):
        self.temporary.cleanup()

    def prepare(self):
        return MODULE.prepare(self.package, self.base, self.item, ROOT / "KMP/self_update.py",
                              self.public_key)

    def assert_refused(self, message):
        with self.assertRaisesRegex(ValueError, message):
            self.prepare()
        self.assertFalse((self.base / ".kmp/client-update/pending.json").exists())
        self.assertEqual((self.base / "KMP/version.txt").read_text().strip(), "1.0")

    def test_refuses_update_without_release_signature(self):
        del self.item["releaseSignature"]
        self.assert_refused("sem a assinatura")

    def test_refuses_signature_from_another_key(self):
        other, _ = make_key(Path(self.temporary.name))
        self.sign_item(other)
        self.assert_refused("não confere")

    def test_refuses_signature_of_another_package(self):
        signed = dict(self.item, packageSha256="0" * 64)
        self.item["releaseSignature"] = sign(self.private_key, MODULE.release_statement(signed),
                                             self.keys)
        self.assert_refused("não confere")

    def test_refuses_malformed_signature(self):
        self.item["releaseSignature"] = "não é base64"
        self.assert_refused("inválida")
        self.item["releaseSignature"] = base64.b64encode(b"x" * 63).decode()
        self.assert_refused("inválida")

    def test_real_release_signature_verifies_with_bundled_key(self):
        # A assinatura de verdade do SHA256SUMS.txt da release 0.2.67.
        sums = (ROOT / "tests/fixtures/client-v0.2.67-SHA256SUMS.txt").read_text()
        digest, name = sums.split()
        item = {"packageSha256": digest, "packageFile": name, "releaseSignature": base64.b64encode(
            (ROOT / "tests/fixtures/client-v0.2.67-SHA256SUMS.txt.sig").read_bytes()).decode()}
        self.assertEqual(MODULE.release_statement(item).decode(), sums)
        MODULE.verify_release_signature(item)
        with self.assertRaisesRegex(ValueError, "não confere"):
            MODULE.verify_release_signature(dict(item, packageFile="KMP-v0.2.68.zip"))

    def test_prepare_apply_and_preserve_runtime_data(self):
        pending = self.prepare()
        self.assertTrue(pending.is_file())
        self.assertTrue((self.base / ".kmp/client-updater.py").is_file())
        self.assertEqual(MODULE.apply(self.base), "2.0")
        self.assertEqual((self.base / "KMP/version.txt").read_text().strip(), "2.0")
        self.assertIn("echo new", (self.base / "KMP.sh").read_text())
        self.assertEqual((self.base / "KMP/conf/state.json").read_text(), "save")
        self.assertEqual((self.base / "KMP/diagnostics/report.zip").read_text(), "report")
        self.assertEqual((self.base / "KMP/peer.txt").read_text(), "192.168.0.1:6881")
        self.assertFalse(pending.exists())

    def test_preserved_data_is_moved_not_copied(self):
        packages = self.base / "KMP/conf/community/packages"
        packages.mkdir(parents=True)
        (packages / "big.zip").write_bytes(b"x" * 4096)
        inode = (packages / "big.zip").stat().st_ino
        self.prepare()
        MODULE.apply(self.base)
        self.assertEqual((self.base / "KMP/conf/community/packages/big.zip").stat().st_ino, inode)

    def test_prepare_uses_updater_from_verified_package(self):
        self.prepare()
        self.assertEqual((self.base / ".kmp/client-updater.py").read_text(), "# updater")

    def test_command_line_apply_records_result(self):
        import contextlib, io, sys
        result = self.base / ".kmp/client-update/result.json"
        self.prepare()
        argv = sys.argv
        try:
            sys.argv = ["self_update.py", "apply", str(self.base)]
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(MODULE.main(), 0)
            self.assertEqual(json.loads(result.read_text()), {"schemaVersion": 1, "ok": True, "version": "2.0"})
            with self.assertRaises(FileNotFoundError):
                MODULE.main()
            self.assertFalse(json.loads(result.read_text())["ok"])
        finally:
            sys.argv = argv

    def test_rejects_wrong_hash_and_version(self):
        self.item["packageSha256"] = "0" * 64
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            self.prepare()
        self.item["packageSha256"] = hashlib.sha256(self.package.read_bytes()).hexdigest()
        self.item["version"] = "3.0"
        with self.assertRaisesRegex(ValueError, "versão interna"):
            self.prepare()

    def test_recovery_rolls_back_or_keeps_committed_update(self):
        class PowerLoss(BaseException):
            pass

        for point in ("prepared", "backed_up", "replaced", "committed"):
            with self.subTest(point=point):
                self.tearDown()
                self.setUp()
                self.prepare()

                def checkpoint(current):
                    if current == point:
                        raise PowerLoss()

                with self.assertRaises(PowerLoss):
                    MODULE.apply(self.base, checkpoint)
                expected = "committed" if point == "committed" else "rolled_back"
                self.assertEqual(MODULE.recover(self.base), expected)
                version = "2.0" if expected == "committed" else "1.0"
                self.assertEqual((self.base / "KMP/version.txt").read_text().strip(), version)
                self.assertTrue((self.base / "KMP/conf/state.json").is_file())


if __name__ == "__main__":
    unittest.main()
