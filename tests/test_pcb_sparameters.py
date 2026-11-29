import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from scripts.pcb_profile import ROOT
from scripts.pcb_sparameters import compare_s4p, read_s4p


def fixture(path, option, frequencies, first_column):
    rows = []
    for frequency in frequencies:
        for index, pair in enumerate(first_column):
            prefix = f"{frequency} " if index == 0 else ""
            # Deliberately different from the first column to detect transposition.
            rows.append(f"{prefix}{pair} 0 0 0 0 0 0 ! row {index + 1}")
    path.write_text(option + "\n" + "\n".join(rows) + "\n")
    return path


class SParameterComparisonTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.baseline = fixture(self.root / "a.s4p", "# GHz S MA R 50", ["1", "2"],
                                ("0.1 90", "1 0", "0.1 0", "0 0"))
        self.candidate = fixture(self.root / "b.s4p", "# MHz S RI R 50", ["1000", "2000"],
                                 ("0 0.1", "0 1", "0 0.01", "0.001 0"))

    def test_cli_uses_first_column_and_compares_normalized_frequency_units(self):
        command = [sys.executable, "-B", str(ROOT / "scripts/pcb_profile.py"), "compare-s4p",
                   "--baseline", str(self.baseline), "--candidate", str(self.candidate),
                   "--band-hz", "1000000000", "2000000000", "--design-revision", "fixture"]
        result = json.loads(subprocess.check_output(command, timeout=30))
        self.assertEqual(result["overall_status"], "NOT_EVALUATED")
        self.assertEqual(len(result["samples"]), 2)
        self.assertEqual(result["samples"][0]["change_db"], {"S11": 0, "S21": 0, "S31": -20, "S41": None})
        self.assertEqual(result["samples"][0]["candidate_db"]["S41"], -60)
        difference = result["samples"][0]["complex_change_abs"]
        self.assertAlmostEqual(difference["S11"], 0)
        self.assertAlmostEqual(difference["S21"], 2 ** 0.5)
        self.assertAlmostEqual(difference["S31"], (0.1 ** 2 + 0.01 ** 2) ** 0.5)
        self.assertAlmostEqual(difference["S41"], 0.001)

    def test_db_phase_wrap_and_unrepresentable_complex_value(self):
        candidate = fixture(self.candidate, "# GHz S DB R 50", ["1", "2"],
                            ("-20 -270", "0 360", "1e9 0", "-60 0"))
        result = compare_s4p(read_s4p(self.baseline), read_s4p(candidate), ["1e9", "2e9"], "fixture")
        difference = result["samples"][0]["complex_change_abs"]
        self.assertAlmostEqual(difference["S11"], 0)
        self.assertAlmostEqual(difference["S21"], 0)
        self.assertIsNone(difference["S31"])

    def test_missing_endpoints_grid_and_reference_mismatches_block_comparison(self):
        candidate = fixture(self.candidate, "# GHz S DB R 75", ["1", "1.5", "2"],
                            ("-10 0", "-1 0", "-40 0", "-50 0"))
        c = read_s4p(candidate)
        self.assertEqual(c["samples"][next(iter(c["samples"]))]["S31"], -40)
        result = compare_s4p(read_s4p(self.baseline), c, ["1e9", "1.9e9"], "fixture")
        self.assertEqual(result["overall_status"], "REVIEW_REQUIRED")
        self.assertEqual(result["samples"], [])
        self.assertEqual({row["reason"] for row in result["issues"]},
                         {"reference_impedance_mismatch", "frequency_grid_mismatch", "band_endpoints_unavailable"})

    def test_rejects_truncated_records_and_nonfinite_parameters(self):
        data = self.candidate.read_text()
        self.candidate.write_text("\n".join(data.splitlines()[:-1]))
        with self.assertRaisesRegex(ValueError, "полные частотные точки"):
            read_s4p(self.candidate)
        self.candidate.write_text(data.replace("0 0.01", "0 inf"))
        with self.assertRaisesRegex(ValueError, "конечными"):
            read_s4p(self.candidate)
