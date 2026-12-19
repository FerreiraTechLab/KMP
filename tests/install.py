import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
import unittest.mock
import zipfile


spec = importlib.util.spec_from_file_location("kmp_install", "KMP/install.py")
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class InstallTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.package = self.base / "example.zip"
        self.item = {
            "id": "example", "version": "1", "infoHash": "a" * 40,
            "revision": 7, "variantId": "aarch64-portmaster",
            "packageFile": "example.zip", "sizeBytes": 1024,
            "install": {"portId": "example", "paths": ["example.sh", "example/"]},
        }

    def tearDown(self):
        self.temp.cleanup()

    def make_zip(self, entries):
        with zipfile.ZipFile(self.package, "w") as archive:
            for name, content in entries.items():
                archive.writestr(name, content)

    def test_install_and_manifest(self):
        self.make_zip({"example.sh": "#!/bin/sh\n", "example/data.txt": "data"})
        manifest = module.install(self.package, self.base, self.item)
        self.assertTrue((self.base / "example.sh").is_file())
        self.assertTrue((self.base / "example.sh").stat().st_mode & 0o111)
        self.assertEqual(json.loads(manifest.read_text())["files"], ["example.sh", "example/data.txt"])
        record = json.loads(manifest.read_text())
        self.assertEqual(record["revision"], 7)
        self.assertEqual(record["variantId"], "aarch64-portmaster")
        with self.assertRaisesRegex(ValueError, "já instalado"):
            module.install(self.package, self.base, self.item)
        (self.base / "example" / "user.txt").write_text("keep")
        module.uninstall(self.base, "example")
        self.assertFalse((self.base / "example.sh").exists())
        self.assertFalse((self.base / "example").exists())
        self.assertFalse((self.base / ".kmp/preserved/example").exists())
        self.assertFalse(manifest.exists())

    def test_rejects_install_without_space_and_says_how_much(self):
        self.make_zip({"example.sh": "#!/bin/sh\n", "example/data.txt": "x" * 4096})
        usage = module.shutil.disk_usage(self.base)
        full = type(usage)(usage.total, usage.total, 10 * 1024 * 1024)
        with unittest.mock.patch.object(module.shutil, "disk_usage", return_value=full):
            with self.assertRaises(ValueError) as error:
                module.install(self.package, self.base, self.item)
        self.assertEqual(str(error.exception),
                         "sem espaço no cartão para extrair o port: precisa de 65 MB, livre 10 MB")
        self.assertFalse((self.base / "example.sh").exists())
        self.assertFalse((self.base / ".kmp" / "manifests" / "example.json").exists())

    def test_reject_escape_without_writing(self):
        self.make_zip({"example.sh": "x", "example/file": "x", "../escape": "x"})
        with self.assertRaisesRegex(ValueError, "caminho inválido"):
            module.install(self.package, self.base, self.item)
        self.assertFalse((self.base / "example.sh").exists())

    def test_reject_other_port(self):
        self.make_zip({"example.sh": "x", "example/file": "x", "other.sh": "x"})
        with self.assertRaisesRegex(ValueError, "fora do pacote"):
            module.install(self.package, self.base, self.item)

    def test_recovers_each_interrupted_install_step(self):
        class PowerLoss(BaseException):
            pass

        for point, expected in (("journaled", "rolled_back"),
                                ("prepared", "rolled_back"),
                                ("replaced:example", "rolled_back"),
                                ("moved:example", "rolled_back"),
                                ("manifest", "committed")):
            with self.subTest(point=point), tempfile.TemporaryDirectory() as directory:
                base = Path(directory)
                package = base / "example.zip"
                with zipfile.ZipFile(package, "w") as archive:
                    archive.writestr("example.sh", "#!/bin/sh\n")
                    archive.writestr("example/data.txt", "data")

                def checkpoint(current):
                    if current == point:
                        raise PowerLoss()

                with self.assertRaises(PowerLoss):
                    module.install(package, base, self.item, checkpoint=checkpoint)
                result = module.recover(base)
                self.assertEqual(result, [("example", expected)])
                manifest = base / ".kmp/manifests/example.json"
                if expected == "committed":
                    self.assertTrue(manifest.is_file())
                    self.assertTrue((base / "example.sh").is_file())
                    self.assertTrue((base / "example/data.txt").is_file())
                else:
                    self.assertFalse(manifest.exists())
                    self.assertFalse((base / "example.sh").exists())
                    self.assertFalse((base / "example").exists())
                self.assertEqual(list((base / ".kmp/transactions").glob("*.json")), [])

    def test_normal_failure_rolls_back_immediately(self):
        self.make_zip({"example.sh": "#!/bin/sh\n", "example/data.txt": "data"})

        def checkpoint(point):
            if point.startswith("moved:"):
                raise RuntimeError("simulated")

        with self.assertRaisesRegex(RuntimeError, "simulated"):
            module.install(self.package, self.base, self.item, checkpoint=checkpoint)
        self.assertFalse((self.base / "example.sh").exists())
        self.assertFalse((self.base / "example").exists())
        self.assertEqual(module.recover(self.base), [])

    def test_rejects_package_with_wrong_sha256(self):
        self.make_zip({"example.sh": "#!/bin/sh\n", "example/data.txt": "data"})
        self.item["packageSha256"] = "0" * 64
        with self.assertRaisesRegex(ValueError, "SHA-256 do pacote não confere"):
            module.install(self.package, self.base, self.item)
        self.assertFalse((self.base / "example.sh").exists())

    def test_uninstall_removes_saves_downloads_and_p2p_tests(self):
        self.make_zip({"example.sh": "#!/bin/sh\n", "example/data.txt": "data"})
        module.install(self.package, self.base, self.item)
        save = self.base / "example/conf/save.json"
        save.parent.mkdir()
        save.write_text("progress")
        torrent = self.base / ".kmp/torrents/example/example.zip"
        torrent.parent.mkdir(parents=True)
        torrent.write_text("package")
        p2p = self.base / ".kmp/p2p-tests/example-123/example.zip"
        p2p.parent.mkdir(parents=True)
        p2p.write_text("package")
        update_cache = self.base / (".kmp/updates/example-" + "b" * 40) / "example.zip"
        update_cache.parent.mkdir(parents=True)
        update_cache.write_text("package")

        module.uninstall(self.base, "example")
        self.assertFalse((self.base / "example").exists())
        self.assertFalse((self.base / ".kmp/preserved/example").exists())
        self.assertFalse((self.base / ".kmp/torrents/example").exists())
        self.assertFalse((self.base / ".kmp/p2p-tests/example-123").exists())
        self.assertFalse(update_cache.parent.exists())
        self.assertFalse((self.base / ".kmp/manifests/example.json").exists())

    def test_update_replaces_package_and_preserves_user_files(self):
        self.make_zip({"example.sh": "#!/bin/sh\necho old\n", "example/data.txt": "old"})
        module.install(self.package, self.base, self.item)
        save = self.base / "example/conf/save.json"
        save.parent.mkdir()
        save.write_text("progress")
        self.item["version"] = "2"
        self.item["infoHash"] = "b" * 40
        self.make_zip({"example.sh": "#!/bin/sh\necho new\n", "example/data.txt": "new",
                       "example/new.txt": "added"})

        manifest = module.update(self.package, self.base, self.item)

        self.assertIn("echo new", (self.base / "example.sh").read_text())
        self.assertEqual((self.base / "example/data.txt").read_text(), "new")
        self.assertEqual((self.base / "example/new.txt").read_text(), "added")
        self.assertEqual(save.read_text(), "progress")
        self.assertEqual(json.loads(manifest.read_text())["version"], "2")
        self.assertFalse(any(self.base.glob(".kmp-backup-*")))

    def test_update_recovers_old_or_committed_version_after_power_loss(self):
        class PowerLoss(BaseException):
            pass

        points = ("journaled", "prepared", "backed_up:example",
                  "replaced:example", "merged", "manifest")
        for point in points:
            with self.subTest(point=point), tempfile.TemporaryDirectory() as directory:
                base = Path(directory)
                package = base / "example.zip"
                with zipfile.ZipFile(package, "w") as archive:
                    archive.writestr("example.sh", "#!/bin/sh\necho old\n")
                    archive.writestr("example/data.txt", "old")
                old_item = dict(self.item)
                old_item["install"] = dict(self.item["install"])
                module.install(package, base, old_item)
                save = base / "example/conf/save.json"
                save.parent.mkdir()
                save.write_text("progress")
                new_item = dict(old_item)
                new_item["version"] = "2"
                new_item["infoHash"] = "b" * 40
                with zipfile.ZipFile(package, "w") as archive:
                    archive.writestr("example.sh", "#!/bin/sh\necho new\n")
                    archive.writestr("example/data.txt", "new")

                def checkpoint(current):
                    if current == point:
                        raise PowerLoss()

                with self.assertRaises(PowerLoss):
                    module.update(package, base, new_item, checkpoint=checkpoint)
                expected = "committed" if point == "manifest" else "rolled_back"
                self.assertEqual(module.recover(base), [("example", expected)])
                record = json.loads((base / ".kmp/manifests/example.json").read_text())
                self.assertEqual(record["version"], "2" if expected == "committed" else "1")
                self.assertIn("echo " + ("new" if expected == "committed" else "old"),
                              (base / "example.sh").read_text())
                self.assertEqual(save.read_text(), "progress")

    def test_reinstall_adopts_save_directory_left_by_older_client(self):
        self.make_zip({"example.sh": "#!/bin/sh\n", "example/data.txt": "data"})
        save = self.base / "example/conf/save.json"
        save.parent.mkdir(parents=True)
        save.write_text("legacy progress")
        module.install(self.package, self.base, self.item)
        self.assertEqual(save.read_text(), "legacy progress")
        self.assertEqual((self.base / "example/data.txt").read_text(), "data")


class SplitLayoutTests(unittest.TestCase):
    """muOS: the .sh goes to <card>/ROMS/Ports and the data to <card>/ports."""

    class PowerLoss(BaseException):
        pass

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        card = Path(self.temp.name)
        self.base = card / "ports"
        self.launchers = card / "ROMS" / "Ports"
        self.base.mkdir()
        self.launchers.mkdir(parents=True)
        self.package = card / "example.zip"
        self.item = {
            "id": "example", "version": "1", "infoHash": "a" * 40,
            "packageFile": "example.zip", "sizeBytes": 1024,
            "install": {"portId": "example", "paths": ["example.sh", "example/"]},
        }

    def tearDown(self):
        self.temp.cleanup()

    def make_zip(self, script="echo old", data="old"):
        with zipfile.ZipFile(self.package, "w") as archive:
            archive.writestr("example.sh", "#!/bin/sh\n" + script + "\n")
            archive.writestr("example/data.txt", data)

    def new_item(self):
        item = dict(self.item)
        item["version"], item["infoHash"] = "2", "b" * 40
        return item

    def test_install_places_launcher_and_data_apart(self):
        self.make_zip()
        manifest = module.install(self.package, self.base, self.item, launchers=str(self.launchers))
        self.assertTrue((self.launchers / "example.sh").is_file())
        self.assertTrue((self.base / "example/data.txt").is_file())
        self.assertFalse((self.base / "example.sh").exists())
        self.assertFalse((self.launchers / "example").exists())
        record = json.loads(manifest.read_text())
        self.assertEqual(record["launcherDir"], str(self.launchers.resolve()))
        self.assertEqual(record["launcherRoots"], ["example.sh"])

        module.uninstall(self.base, "example")
        self.assertFalse((self.launchers / "example.sh").exists())
        self.assertFalse((self.base / "example").exists())
        self.assertFalse(manifest.exists())

    def test_same_directory_keeps_the_old_manifest_format(self):
        self.make_zip()
        manifest = module.install(self.package, self.base, self.item, launchers=str(self.base))
        self.assertNotIn("launcherDir", json.loads(manifest.read_text()))
        self.assertTrue((self.base / "example.sh").is_file())

    def test_occupied_launcher_is_not_overwritten(self):
        self.make_zip()
        (self.launchers / "example.sh").write_text("manual port")
        with self.assertRaisesRegex(ValueError, "destino já ocupado"):
            module.install(self.package, self.base, self.item, launchers=str(self.launchers))
        self.assertEqual((self.launchers / "example.sh").read_text(), "manual port")
        self.assertFalse((self.base / "example").exists())

    def test_missing_launcher_directory_is_rejected(self):
        self.make_zip()
        with self.assertRaisesRegex(ValueError, "pasta de launchers não existe"):
            module.install(self.package, self.base, self.item, launchers=str(self.launchers / "nada"))

    def test_update_keeps_the_layout_without_the_option(self):
        self.make_zip()
        module.install(self.package, self.base, self.item, launchers=str(self.launchers))
        save = self.base / "example/conf/save.json"
        save.parent.mkdir()
        save.write_text("progress")
        self.make_zip("echo new", "new")
        manifest = module.update(self.package, self.base, self.new_item())
        self.assertIn("echo new", (self.launchers / "example.sh").read_text())
        self.assertFalse((self.base / "example.sh").exists())
        self.assertEqual((self.base / "example/data.txt").read_text(), "new")
        self.assertEqual(save.read_text(), "progress")
        self.assertEqual(json.loads(manifest.read_text())["launcherRoots"], ["example.sh"])

    def test_update_moves_a_single_directory_port_to_the_split_layout(self):
        self.make_zip()
        module.install(self.package, self.base, self.item)
        self.make_zip("echo new", "new")
        module.update(self.package, self.base, self.new_item(), launchers=str(self.launchers))
        self.assertIn("echo new", (self.launchers / "example.sh").read_text())
        self.assertFalse((self.base / "example.sh").exists())

    def test_recovers_each_interrupted_install_step(self):
        for point, expected in (("journaled", "rolled_back"), ("prepared", "rolled_back"),
                                ("replaced:example.sh", "rolled_back"),
                                ("moved:example.sh", "rolled_back"),
                                ("moved:example", "rolled_back"), ("manifest", "committed")):
            with self.subTest(point=point):
                self.tearDown()
                self.setUp()
                self.make_zip()

                def checkpoint(current):
                    if current == point:
                        raise self.PowerLoss()

                with self.assertRaises(self.PowerLoss):
                    module.install(self.package, self.base, self.item, checkpoint=checkpoint,
                                   launchers=str(self.launchers))
                self.assertEqual(module.recover(self.base), [("example", expected)])
                installed = expected == "committed"
                self.assertEqual((self.launchers / "example.sh").exists(), installed)
                self.assertEqual((self.base / "example").exists(), installed)
                self.assertFalse((self.base / "example.sh").exists())

    def test_update_recovers_after_power_loss(self):
        for move in (False, True):
            for point in ("journaled", "prepared", "backed_up:example", "backed_up:example.sh",
                          "replaced:example", "replaced:example.sh", "merged", "manifest"):
                with self.subTest(move=move, point=point):
                    self.tearDown()
                    self.setUp()
                    self.make_zip()
                    # move=True: o port estava todo em ports/ (0.2.62) e passa ao layout do muOS.
                    module.install(self.package, self.base, self.item,
                                   launchers=None if move else str(self.launchers))
                    old_script = (self.base if move else self.launchers) / "example.sh"
                    self.make_zip("echo new", "new")

                    def checkpoint(current):
                        if current == point:
                            raise self.PowerLoss()

                    with self.assertRaises(self.PowerLoss):
                        module.update(self.package, self.base, self.new_item(), checkpoint=checkpoint,
                                      launchers=str(self.launchers))
                    expected = "committed" if point == "manifest" else "rolled_back"
                    self.assertEqual(module.recover(self.base), [("example", expected)])
                    if expected == "committed":
                        self.assertIn("echo new", (self.launchers / "example.sh").read_text())
                        self.assertEqual(old_script.exists(), not move)
                    else:
                        self.assertIn("echo old", old_script.read_text())
                        if move:
                            self.assertFalse((self.launchers / "example.sh").exists())
                    self.assertFalse(any(self.base.glob(".kmp-*")))

    def test_command_line_option(self):
        self.make_zip()
        item_file = self.base.parent / "item.json"
        item_file.write_text(json.dumps(self.item))
        module.main(["install", str(self.package), str(self.base), str(item_file),
                     "--launchers", str(self.launchers)])
        self.assertTrue((self.launchers / "example.sh").is_file())
        with self.assertRaisesRegex(ValueError, "precisa de uma pasta"):
            module.main(["install", str(self.package), str(self.base), str(item_file), "--launchers"])


if __name__ == "__main__":
    unittest.main()
