from collections import Counter, defaultdict
from itertools import combinations, product
import json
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
        variants = (("baseline", 6), ("candidate", 63))
        for (variant, barrel_count), mode in product(variants, ("dry", "air", "lumped", "wide", "narrow")):
            with self.subTest(variant=variant, mode=mode), tempfile.TemporaryDirectory() as directory:
                geo = Path(directory) / f"{variant}.geo"
                mesh = geo.with_suffix(".msh")
                command = [sys.executable, str(GENERATOR), "--geo", variant]
                if mode != "dry":
                    command.extend(["--air-height-mm", "2"])
                if mode in ("lumped", "wide", "narrow"):
                    command.append("--lumped-ports")
                if mode in ("wide", "narrow"):
                    command.extend(["--air-side-margin-mm", "2", "--local-mesh-mm", "0.16"])
                if mode == "narrow":
                    command.extend(["--port-width-mm", "0.146"])
                with geo.open("w", encoding="utf-8") as output:
                    subprocess.run(command, stdout=output, check=True, timeout=15)
                result = subprocess.run(
                    ["gmsh", str(geo), "-3", "-format", "msh2", "-o", str(mesh), "-nopopup"],
                    capture_output=True, text=True, timeout=120,
                )
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                lumped = mode in ("lumped", "wide", "narrow")
                self.assert_shared_faces(mesh, barrel_count, mode != "dry", lumped,
                                         mode in ("wide", "narrow"))
                if mode == "narrow":
                    self.assert_port_width(mesh)
                if mode in ("lumped", "wide", "narrow"):
                    self.assert_palace_excitations(mesh)

    def assert_shared_faces(self, mesh, barrel_count, with_air=False, lumped=False, wide=False):
        lines = mesh.read_text(encoding="utf-8").splitlines()
        physical_names = {}
        for record in read_section(lines, "PhysicalNames"):
            dimension, tag, name = record.split(maxsplit=2)
            physical_names[int(dimension), int(tag)] = name.strip('"')

        volume_faces = defaultdict(Counter)
        conductor_faces = Counter()
        surface_entities = defaultdict(set)
        volume_entities = defaultdict(set)
        for record in read_section(lines, "Elements"):
            _, kind, tag_count, *fields = map(int, record.split())
            physical_tag, entity = fields[:2]
            nodes = tuple(sorted(fields[tag_count:]))
            if kind == 4:
                name = physical_names[3, physical_tag]
                volume_entities[name].add(entity)
                volume_faces[name].update(combinations(nodes, 3))
            elif kind == 2:
                name = physical_names[2, physical_tag]
                conductor_faces[name, nodes] += 1
                surface_entities[name].add(entity)

        expected = dict.fromkeys(
            ("driven", "victim", "negative_ground", "center_ground", "positive_ground", "lower_ground"), 1,
        )
        expected["via_barrels"] = barrel_count
        expected_volumes = {"substrate": 1}
        if with_air:
            expected_volumes["air"] = barrel_count + 1
            expected.update(port_near=2, port_far=2, via_openings=barrel_count, outer_air=3, outer_substrate=2)
        if wide:
            expected["outer_air"] = 5
        terminals = {"port_1": "driven", "port_2": "driven", "port_3": "victim", "port_4": "victim"} if lumped else {}
        if lumped:
            expected.update(dict.fromkeys(terminals, 1), port_near=4, port_far=4)
        self.assertEqual({name: len(tags) for name, tags in volume_entities.items()}, expected_volumes)
        self.assertEqual({name: len(tags) for name, tags in surface_entities.items()}, expected)
        surface_edges = defaultdict(set)
        faces = Counter()
        port_materials = defaultdict(set)
        tagged_exterior = set()
        for (name, nodes), count in conductor_faces.items():
            faces[nodes] += count
            if with_air:
                surface_edges[name].update(combinations(nodes, 2))
            substrate = volume_faces["substrate"][nodes]
            air = volume_faces["air"][nodes]
            if substrate + air == 1:
                tagged_exterior.add(nodes)
            if name in ("port_near", "port_far"):
                self.assertIn((substrate, air), ((1, 0), (0, 1)))
                port_materials[name].add((substrate, air))
            elif name in terminals or name == "outer_substrate":
                self.assertEqual((substrate, air), (1, 0))
            elif name in ("via_openings", "outer_air"):
                self.assertEqual((substrate, air), (0, 1))
            else:
                expected_air = int(with_air and name != "lower_ground")
                self.assertEqual((substrate, air), (1, expected_air), name)
        if with_air:
            domain_faces = volume_faces["substrate"] + volume_faces["air"]
            self.assertEqual(tagged_exterior, {face for face, count in domain_faces.items() if count == 1})
            for port in ("port_near", "port_far"):
                self.assertEqual(port_materials[port], {(1, 0), (0, 1)})
                contacts = []
                for conductor in ("driven", "victim", "lower_ground", "center_ground",
                                  "negative_ground", "positive_ground"):
                    shared = surface_edges[port] & surface_edges[conductor]
                    self.assertTrue(shared, (port, conductor))
                    contacts.append({node for edge in shared for node in edge})
                for first, second in combinations(contacts, 2):
                    self.assertTrue(first.isdisjoint(second), port)
        for port, signal in terminals.items():
            contacts = {name for name in ("driven", "victim", "lower_ground", "center_ground",
                                          "negative_ground", "positive_ground", "via_barrels")
                        if surface_edges[port] & surface_edges[name]}
            self.assertEqual(contacts, {signal, "lower_ground"}, port)
            end = "port_near" if port in ("port_1", "port_3") else "port_far"
            self.assertTrue(surface_edges[port] & surface_edges[end], port)
        self.assertTrue(all(count == 1 for count in faces.values()), "Duplicate physical surface triangles")

    def assert_port_width(self, mesh):
        lines = mesh.read_text(encoding="utf-8").splitlines()
        port_tags = {}
        for record in read_section(lines, "PhysicalNames"):
            dimension, tag, name = record.split(maxsplit=2)
            if dimension == "2" and name.strip('"') in ("port_1", "port_2", "port_3", "port_4"):
                port_tags[int(tag)] = name.strip('"')
        y_coordinates = {}
        for record in read_section(lines, "Nodes"):
            node, _, y, _ = record.split()
            y_coordinates[int(node)] = float(y)
        port_y = defaultdict(set)
        for record in read_section(lines, "Elements"):
            _, kind, tag_count, *fields = map(int, record.split())
            if kind == 2 and fields[0] in port_tags:
                port_y[port_tags[fields[0]]].update(y_coordinates[node] for node in fields[tag_count:])
        for index, center in enumerate((-0.598, -0.598, 0.598, 0.598), 1):
            coords = port_y[f"port_{index}"]
            self.assertAlmostEqual(min(coords), center - 0.073)
            self.assertAlmostEqual(max(coords), center + 0.073)

    def assert_palace_excitations(self, mesh):
        groups = {}
        for record in read_section(mesh.read_text(encoding="utf-8").splitlines(), "PhysicalNames"):
            dimension, tag, name = record.split(maxsplit=2)
            if dimension == "2":
                groups[name.strip('"')] = int(tag)

        for excitation in range(1, 5):
            config = json.loads(subprocess.check_output(
                [sys.executable, str(GENERATOR.with_name("via_fence_palace.py")), str(mesh),
                 "--excite", str(excitation), "--output-dir", str(mesh.parent / f"result-{excitation}")],
                timeout=15,
            ))
            boundaries = config["Boundaries"]
            ports = boundaries["LumpedPort"]
            self.assertEqual([port["Index"] for port in ports if port["Excitation"]], [excitation])
            self.assertEqual([port["Attributes"] for port in ports],
                             [[groups[f"port_{n}"]] for n in range(1, 5)])
            assigned = boundaries["PEC"]["Attributes"] + boundaries["Absorbing"]["Attributes"]
            assigned += [tag for port in ports for tag in port["Attributes"]]
            self.assertCountEqual(assigned, groups.values())
