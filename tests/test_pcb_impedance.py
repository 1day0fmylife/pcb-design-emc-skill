import json
import subprocess
import sys
import unittest
from hashlib import sha256
from math import sqrt

from scripts.pcb_impedance import elliptic_ratio, estimate_impedance, grounded_coplanar
from scripts.pcb_profile import ROOT, ProfileReview


EXAMPLE = ROOT / "examples" / "impedance-cross-section.example.yaml"


class ImpedanceEstimateTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.section = ProfileReview().load_validated(EXAMPLE, "impedance-cross-section")

    def test_elliptic_ratio_and_homogeneous_dielectric_limit(self):
        self.assertAlmostEqual(elliptic_ratio(1 / sqrt(2)), 1)
        close, effective = grounded_coplanar(1.5, 0.5, 1)
        wide, _ = grounded_coplanar(1.5, 1, 1)
        self.assertEqual(effective, 1)
        self.assertLess(close, wide)

    def test_missing_and_nonfinite_inputs_require_review(self):
        missing = estimate_impedance(self.section | {"relative_permittivity": None})
        self.assertEqual(missing["overall_status"], "REVIEW_REQUIRED")
        self.assertIn("relative_permittivity", missing["missing_inputs"])
        self.assertEqual(missing["estimates"], {})
        unsourced = estimate_impedance(self.section | {"dielectric_source": None})
        self.assertEqual(unsourced["overall_status"], "REVIEW_REQUIRED")
        self.assertIn("dielectric_source", unsourced["missing_inputs"])
        self.assertEqual(set(unsourced["estimates"]), {"microstrip", "grounded_coplanar"})
        invalid = estimate_impedance(self.section | {"trace_width_mm": float("inf")})
        self.assertEqual(invalid["overall_status"], "REVIEW_REQUIRED")
        self.assertIsNone(invalid["dimensions"]["trace_width_mm"])
        self.assertEqual(invalid["issues"][0]["reason"], "nonfinite_dimension")
        json.dumps(invalid, allow_nan=False)

    def test_disagreement_of_models_at_wide_gap_requires_review(self):
        result = estimate_impedance(self.section | {"coplanar_gap_mm": 50 * self.section["height_to_reference_mm"]})
        self.assertEqual(result["overall_status"], "REVIEW_REQUIRED")
        self.assertEqual(result["issues"], [{"reason": "comparison_not_resolved_by_models"}])
        self.assertEqual(set(result["estimates"]), {"microstrip", "grounded_coplanar"})

    def test_cli_estimates_published_example_dimensions_and_tracks_source(self):
        data = EXAMPLE.read_bytes()
        result = json.loads(subprocess.check_output(
            [sys.executable, "-B", str(ROOT / "scripts" / "pcb_profile.py"),
             "estimate-impedance", "--section", str(EXAMPLE)], timeout=30,
        ))
        self.assertEqual(result["overall_status"], "NOT_EVALUATED")
        self.assertEqual(result["section_artifact"]["sha256"], sha256(data).hexdigest())
        self.assertEqual(result["rule_id"], "PCB-HS-001")
        self.assertAlmostEqual(result["estimates"]["microstrip"]["characteristic_impedance_ohm"], 53.297073, places=5)
        self.assertAlmostEqual(result["estimates"]["grounded_coplanar"]["characteristic_impedance_ohm"], 51.372558, places=5)
        self.assertAlmostEqual(result["change_ohm"], -1.924515, places=5)
        self.assertEqual(result["geometry_source"], self.section["geometry_source"])
