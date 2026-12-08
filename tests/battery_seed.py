import sys
import subprocess
import importlib.util
from pathlib import Path
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("battery_seed", ROOT / "KMP" / "battery_seed.py")
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


class BatterySeedTest(unittest.TestCase):
    def test_reads_only_battery_supplies_and_uses_lowest_level(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name, kind, capacity in (("BAT0", "Battery", "45"),
                                         ("BAT1", "Battery", "31"),
                                         ("AC", "Mains", "1")):
                supply = root / name
                supply.mkdir()
                (supply / "type").write_text(kind)
                (supply / "capacity").write_text(capacity)
            self.assertEqual(MODULE.battery_percent(root), 31)

    def test_missing_battery_returns_none(self):
        with tempfile.TemporaryDirectory() as directory:
            self.assertIsNone(MODULE.battery_percent(Path(directory)))

    def test_paused_state_round_trip(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "paused.json"
            MODULE.save_paused(path, {"abc", "def"})
            self.assertEqual(MODULE.load_paused(path), {"abc", "def"})


    def test_set_process_name_escapes_killall_python3(self):
        # O PortMaster roda `killall python3` ao sair de um port; o killall compara o comm.
        if not Path("/proc/self/comm").exists():
            self.skipTest("sem /proc")
        code = ("import importlib.util, sys; "
                "spec = importlib.util.spec_from_file_location('m', sys.argv[1]); "
                "m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); "
                "ok = m.set_process_name('kmp-battery'); "
                "print(ok, open('/proc/self/comm').read().strip())")
        result = subprocess.run([sys.executable, "-c", code, str(ROOT / "KMP" / "battery_seed.py")],
                                capture_output=True, text=True, check=True)
        self.assertEqual(result.stdout.split(), ["True", "kmp-battery"])

    def make_supplies(self, root, supplies):
        for name, values in supplies.items():
            supply = root / name
            supply.mkdir()
            for key, value in values.items():
                (supply / key).write_text(value + "\n")

    def test_external_power_detection(self):
        cases = (
            ({"BAT0": {"type": "Battery", "capacity": "20", "status": "Discharging"},
              "AC": {"type": "Mains", "online": "0"}}, False),
            ({"BAT0": {"type": "Battery", "capacity": "20", "status": "Discharging"},
              "AC": {"type": "Mains", "online": "1"}}, True),
            ({"BAT0": {"type": "Battery", "capacity": "20", "status": "Charging"}}, True),
            ({"BAT0": {"type": "Battery", "capacity": "100", "status": "Full"}}, True),
            ({"usb": {"type": "USB", "online": "1"}}, True),
            ({"BAT0": {"type": "Battery", "capacity": "20"}}, False),   # sem status
        )
        for supplies, expected in cases:
            with self.subTest(supplies=supplies), tempfile.TemporaryDirectory() as directory:
                self.make_supplies(Path(directory), supplies)
                self.assertEqual(MODULE.external_power(Path(directory)), expected)
        self.assertFalse(MODULE.external_power(Path("/caminho/que/nao/existe")))

    def test_charger_keeps_seeding_below_threshold(self):
        calls = []

        class Rpc:
            def __init__(self, *args):
                pass

            def call(self, method, params=None):
                calls.append(method)
                return [{"gid": "abc", "seeder": "true"}]

        class Stop(Exception):
            pass

        def stop(_):
            raise Stop()

        originals = (MODULE.AriaRpc, MODULE.battery_percent, MODULE.external_power, MODULE.time.sleep)
        try:
            MODULE.AriaRpc, MODULE.time.sleep = Rpc, stop
            MODULE.battery_percent = lambda: 20
            with tempfile.TemporaryDirectory() as directory:
                state = Path(directory) / "paused.json"
                MODULE.external_power = lambda: True
                with self.assertRaises(Stop):
                    MODULE.run("http://x", "s", 30, 15, state)
                self.assertNotIn("aria2.forcePause", calls)

                MODULE.external_power = lambda: False
                with self.assertRaises(Stop):
                    MODULE.run("http://x", "s", 30, 15, state)
                self.assertIn("aria2.forcePause", calls)
                self.assertEqual(MODULE.load_paused(state), {"abc"})

                calls.clear()
                MODULE.external_power = lambda: True   # carregador ligado de novo: retoma
                with self.assertRaises(Stop):
                    MODULE.run("http://x", "s", 30, 15, state)
                self.assertEqual(calls, ["aria2.unpause"])
                self.assertEqual(MODULE.load_paused(state), set())
        finally:
            MODULE.AriaRpc, MODULE.battery_percent, MODULE.external_power, MODULE.time.sleep = originals


if __name__ == "__main__":
    unittest.main()
