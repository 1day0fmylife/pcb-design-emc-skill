import json
import subprocess
import sys
import tempfile
import unittest
from hashlib import sha256
from importlib.util import find_spec
from math import sqrt
from pathlib import Path

from scripts.kicad_via_fence import inventory_via_fence
from scripts.pcb_profile import ROOT


TRACE = "ed812860-23a7-4ac1-8e71-c7aa7c67fc64"
FIRST = "ae29fd0d-4637-41cd-9cb6-220cc4a0ac0e"
SECOND = "58092714-4513-442e-bfa8-21fa7d2309ed"
THIRD = "afc0f447-75d4-4c00-b10c-3a85a66ca416"
DEMO = Path("/usr/share/kicad/demos/stickhub/StickHub.kicad_pcb")


class ViaFenceInventoryTest(unittest.TestCase):
    def setUp(self):
        self.context = {
            "design_revision": "A", "board_source": "fixture.kicad_pcb", "board_sha256": "a" * 64,
            "trace_uuid": TRACE, "reference_net": "GND", "reference_layer": "In1.Cu",
            "rows": {"outer": [SECOND, FIRST]},
        }
        layers = ["F.Cu", "In1.Cu", "B.Cu"]
        self.vias = {
            uuid: {"center": center, "drill": 300, "span_layers": layers.copy(),
                   "pad_diameters": {"F.Cu": 500, "In1.Cu": 600, "B.Cu": 500}}
            for uuid, center in ((FIRST, (200, 1100)), (SECOND, (1000, 3000)))
        }
        self.board = {
            "source": "fixture.kicad_pcb", "board_sha256": "a" * 64, "pcbnew_version": "10.0.8",
            "items": {
                TRACE: {"kind": "PCB_TRACK", "net": "SIGNAL", "layers": ["F.Cu"]},
                FIRST: {"kind": "PCB_VIA", "net": "GND"},
                SECOND: {"kind": "PCB_VIA", "net": "GND"},
            },
            "trace_geometry": {
                "units_per_mm": 1000,
                "tracks": {TRACE: {"segment": ((0, 0), (3000, 4000)), "width": 200}},
            },
            "via_geometry": {"copper_layers": layers, "vias": self.vias},
        }

    def test_orders_projections_and_reports_axis_pitch_and_physical_pitch(self):
        report = inventory_via_fence(self.board, self.context)
        self.assertEqual(report["overall_status"], "NOT_EVALUATED")
        self.assertEqual(report["track"]["length_mm"], 5)
        self.assertTrue(report["board"]["sha256_verified_against_context"])
        row = report["rows"]["outer"]
        self.assertEqual([via["uuid"] for via in row["vias"]], [FIRST, SECOND])
        self.assertEqual([via["signed_offset_mm"] for via in row["vias"]], [0.5, 1.0])
        self.assertEqual(row["vias"][0]["nominal_pad_diameters_mm"]["In1.Cu"], 0.6)
        pitch, = row["pitch_steps"]
        self.assertEqual(pitch["along_track_mm"], 2)
        self.assertAlmostEqual(pitch["center_to_center_mm"], sqrt(4.25))

    def test_unresolved_reference_or_projection_leaves_row_for_review(self):
        self.board["items"][SECOND]["net"] = "OTHER"
        self.vias[SECOND].update(center=(3000, 2500), drill=0, span_layers=["In1.Cu", "B.Cu"])
        report = inventory_via_fence(self.board, self.context)
        row = report["rows"]["outer"]
        self.assertEqual(report["overall_status"], "REVIEW_REQUIRED")
        self.assertEqual(row["pitch_steps"], [])
        self.assertEqual({issue["reason"] for issue in row["issues"]}, {
            "via_reference_net_unconfirmed", "via_span_does_not_cover_layers", "via_dimensions_unconfirmed",
            "row_on_both_sides_of_track",
        })
        self.vias[SECOND]["center"] = (6000, 2500)
        row = inventory_via_fence(self.board, self.context)["rows"]["outer"]
        self.assertIn("via_outside_track_projection", {issue["reason"] for issue in row["issues"]})

    def test_missing_via_and_mismatched_board_block_pitch(self):
        del self.board["items"][SECOND]
        row = inventory_via_fence(self.board, self.context)["rows"]["outer"]
        self.assertEqual(row["issues"], [{"uuid": SECOND, "reason": "via_uuid_not_found"}])
        self.assertEqual(row["pitch_steps"], [])
        self.context["board_sha256"] = "b" * 64
        report = inventory_via_fence(self.board, self.context)
        self.assertEqual(report["overall_status"], "REVIEW_REQUIRED")
        self.assertEqual(report["issues"], ["board_sha256_mismatch"])
        self.assertEqual(report["rows"], {})

    @unittest.skipUnless(find_spec("pcbnew") and DEMO.is_file(), "Нужны pcbnew и демонстрационная плата StickHub")
    def test_cli_reads_native_vias_without_changing_the_board(self):
        digest = sha256(DEMO.read_bytes()).hexdigest()
        context = self.context | {"board_source": DEMO.name, "board_sha256": digest, "reference_layer": "B.Cu",
                                  "rows": {"sample": [THIRD, FIRST, SECOND]}}
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "context.json"
            path.write_text(json.dumps(context), encoding="utf-8")
            result = json.loads(subprocess.check_output(
                [sys.executable, "-B", str(ROOT / "scripts/pcb_profile.py"), "inventory-via-fence",
                 "--board", str(DEMO), "--context", str(path)], timeout=30,
            ))
        self.assertEqual(result["overall_status"], "NOT_EVALUATED")
        self.assertEqual(result["track"]["net"], "/U4D-")
        row = result["rows"]["sample"]
        self.assertEqual([step["along_track_mm"] for step in row["pitch_steps"]], [1.18, 3.47])
        self.assertTrue(all(via["span_layers"] == ["F.Cu", "B.Cu"] for via in row["vias"]))
        self.assertEqual(sha256(DEMO.read_bytes()).hexdigest(), digest)
