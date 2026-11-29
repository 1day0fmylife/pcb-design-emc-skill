from collections import Counter, defaultdict
from itertools import combinations
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


GENERATOR = Path(__file__).resolve().parents[1] / "examples" / "via_fence_ab.py"


def read_section(lines, name):
    start = lines.index(f"${name}") + 2
    return lines[start:lines.index(f"$End{name}", start)]


class ViaFenceMeshTest(unittest.TestCase):
    @unittest.skipUnless(shutil.which("gmsh"), "Gmsh is required to verify shared mesh faces")
    def test_conductor_faces_are_on_substrate_boundary(self):
        for variant, barrel_count in (("baseline", 6), ("candidate", 63)):
            with self.subTest(variant=variant), tempfile.TemporaryDirectory() as directory:
                geo = Path(directory) / f"{variant}.geo"
                mesh = geo.with_suffix(".msh")
                with geo.open("w", encoding="utf-8") as output:
                    subprocess.run([sys.executable, str(GENERATOR), "--geo", variant],
                                   stdout=output, check=True, timeout=15)
                result = subprocess.run(
                    ["gmsh", str(geo), "-3", "-format", "msh2", "-o", str(mesh), "-nopopup"],
                    capture_output=True, text=True, timeout=120,
                )
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assert_shared_faces(mesh, barrel_count)

    def assert_shared_faces(self, mesh, barrel_count):
        lines = mesh.read_text(encoding="utf-8").splitlines()
        physical_names = {}
        for record in read_section(lines, "PhysicalNames"):
            dimension, tag, name = record.split(maxsplit=2)
            physical_names[int(dimension), int(tag)] = name.strip('"')

        boundary_faces = Counter()
        conductor_faces = Counter()
        surface_entities = defaultdict(set)
        volume_entities = set()
        for record in read_section(lines, "Elements"):
            _, kind, tag_count, *fields = map(int, record.split())
            physical_tag, entity = fields[:2]
            nodes = tuple(sorted(fields[tag_count:]))
            if kind == 4:
                self.assertEqual(physical_names[3, physical_tag], "substrate")
                volume_entities.add(entity)
                boundary_faces.update(combinations(nodes, 3))
            elif kind == 2:
                name = physical_names[2, physical_tag]
                conductor_faces[nodes] += 1
                surface_entities[name].add(entity)

        expected = dict.fromkeys(
            ("driven", "victim", "negative_ground", "center_ground", "positive_ground", "lower_ground"), 1,
        )
        expected["via_barrels"] = barrel_count
        self.assertEqual(len(volume_entities), 1)
        self.assertEqual({name: len(tags) for name, tags in surface_entities.items()}, expected)
        self.assertTrue(all(count == 1 for count in conductor_faces.values()), "Duplicate conductor triangles")
        unmatched = sum(boundary_faces[face] != 1 for face in conductor_faces)
        self.assertEqual(unmatched, 0, "Conductor triangles must be exterior faces of the dielectric mesh")
