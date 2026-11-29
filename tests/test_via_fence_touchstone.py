import csv
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from pcb_sparameters import read_s4p


class ViaFenceTouchstoneTest(unittest.TestCase):
    def write_columns(self, root, last_frequency="1.05"):
        paths = []
        for source in range(1, 5):
            path = root / f"port-{source}.csv"
            paths.append(path)
            pairs = [(f"|S[{receiver}][{source}]| (dB)", f"arg(S[{receiver}][{source}]) (deg.)")
                     for receiver in range(1, 5)]
            with path.open("w", newline="", encoding="ascii") as stream:
                writer = csv.writer(stream)
                writer.writerow([" f (GHz)", *(name for pair in pairs for name in pair)])
                fields = [value for receiver in range(1, 5)
                          for value in (-(10 * receiver + source), receiver - source)]
                writer.writerow(["1.0", *fields])
                writer.writerow([last_frequency if source == 4 else "1.05", *fields])
        return paths

    def convert(self, paths):
        return subprocess.run([sys.executable, str(ROOT / "examples" / "via_fence_touchstone.py"), *paths],
                              capture_output=True, text=True, timeout=15)

    def test_rows_follow_touchstone_order_and_round_trip(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            result = self.convert(self.write_columns(root))
            self.assertEqual(result.returncode, 0, result.stderr)
            lines = result.stdout.splitlines()
            self.assertEqual(lines[0], "# GHz S MA R 50")
            for receiver, line in enumerate(lines[1:5], 1):
                values = list(map(float, line.split()[-8:]))
                for source in range(1, 5):
                    self.assertAlmostEqual(values[2 * source - 2], 10 ** (-(receiver * 10 + source) / 20))
                    self.assertEqual(values[2 * source - 1], receiver - source)
            path = root / "combined.s4p"
            path.write_text(result.stdout, encoding="ascii")
            report = read_s4p(path)
            self.assertEqual(report["reference_ohm"], 50)
            first = next(iter(report["samples"].values()))
            for receiver in range(1, 5):
                self.assertAlmostEqual(first[f"S{receiver}1"], -(10 * receiver + 1))

    def test_rejects_mismatched_frequency_grid_and_swapped_ports(self):
        with tempfile.TemporaryDirectory() as directory:
            paths = self.write_columns(Path(directory), last_frequency="1.10")
            result = self.convert(paths)
            self.assertEqual(result.returncode, 2)
            self.assertIn("частотные сетки", result.stderr)
            result = self.convert([paths[1], paths[0], *paths[2:]])
            self.assertEqual(result.returncode, 2)
            self.assertIn("возбуждения порта 1", result.stderr)
