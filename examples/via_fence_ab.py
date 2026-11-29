"""Экспорт учебной постановки via fence A/B в JSON через stdout."""

import argparse
import json


def study():
    length = 20
    height = 0.152
    bands = (
        ("driven", [-0.744, -0.452]),
        ("victim", [0.452, 0.744]),
        ("center_ground", [-0.300, 0.300]),
        ("negative_ground", [-4, -0.896]),
        ("positive_ground", [0.896, 4]),
    )
    row_centers = (-1.196, 0, 1.196)
    common = [[x, y] for x in (0.5, 19.5) for y in row_centers]
    interior = [[x, y] for x in range(1, 20) for y in row_centers]
    return {
        "design_revision": "VIA-FENCE-AB-01",
        "overall_status": "NOT_EVALUATED",
        "geometry_unit": "mm",
        "dielectric": {
            "min_xyz": [0, -4, 0], "max_xyz": [length, 4, height],
            "relative_permittivity": 3.8, "loss_tangent": 0,
        },
        "upper_medium": "air",
        "conductor_model": "perfect_electric_conductor",
        "reference_plane": {"id": "lower_ground", "x": [0, length], "y": [-4, 4], "z": 0},
        "upper_strips": [{"id": name, "x": [0, length], "y": span, "z": height} for name, span in bands],
        "via_model": {
            "z_span": [0, height], "drill_diameter": 0.30, "land_diameter": 0.50,
            "drill_medium": "air", "conductive_barrel": True, "annular_lands_at_both_ends": True,
        },
        "variants": {
            "baseline": {"via_centers_xy": common, "export": "baseline.s4p"},
            "candidate": {"via_centers_xy": common + interior, "export": "candidate.s4p"},
        },
        "ports": [
            {"number": 1, "strip": "driven", "x": 0},
            {"number": 2, "strip": "driven", "x": length},
            {"number": 3, "strip": "victim", "x": 0},
            {"number": 4, "strip": "victim", "x": length},
        ],
        "port_reference": "lower_ground",
        "reference_ohm": 50,
        "frequency_hz": list(range(1_000_000_000, 6_000_000_001, 50_000_000)),
    }


def gmsh_geometry(model, variant):
    """Сгенерировать поверхности PEC и объём диэлектрика в миллиметрах."""
    dielectric = model["dielectric"]
    xmin, ymin, zmin = dielectric["min_xyz"]
    xmax, ymax, zmax = dielectric["max_xyz"]
    height = zmax - zmin
    radius = model["via_model"]["drill_diameter"] / 2
    centers = model["variants"][variant]["via_centers_xy"]
    lines = ['SetFactory("OpenCASCADE");', "// Coordinates in mm. Geometry only.",
             "substrate = newv;",
             f"Box(substrate) = {{{xmin}, {ymin}, {zmin}, {xmax-xmin}, {ymax-ymin}, {height}}};",
             "drills[] = {};", "barrels[] = {};"]
    for x, y in centers:
        lines.extend([
            "drill = newv;",
            f"Cylinder(drill) = {{{x}, {y}, {zmin}, 0, 0, {height}, {radius}}};",
            "drills[] += {drill};",
            "rim = newl;",
            f"Circle(rim) = {{{x}, {y}, {zmin}, {radius}, 0, 2*Pi}};",
            f"barrel[] = Extrude {{0, 0, {height}}} {{ Curve{{rim}}; }};",
            "barrels[] += {barrel[1]};",
        ])
    lines.extend([
        "dielectric[] = BooleanDifference{ Volume{substrate}; Delete; }{ Volume{drills[]}; Delete; };",
        'Physical Volume("substrate") = {dielectric[]};',
        'Physical Surface("via_barrels") = {barrels[]};',
    ])
    for sheet in (model["reference_plane"], *model["upper_strips"]):
        x1, x2 = sheet["x"]
        y1, y2 = sheet["y"]
        z = sheet["z"]
        drill_centers = [(x, y) for x, y in centers
                         if x1 <= x - radius and x + radius <= x2 and y1 <= y - radius and y + radius <= y2]
        lines.extend(["sheet = news;", f"Rectangle(sheet) = {{{x1}, {y1}, {z}, {x2-x1:.12g}, {y2-y1:.12g}}};"])
        if drill_centers:
            lines.append("disks[] = {};")
            for x, y in drill_centers:
                lines.extend(["disk = news;", f"Disk(disk) = {{{x}, {y}, {z}, {radius}, {radius}}};",
                              "disks[] += {disk};"])
            lines.append("metal[] = BooleanDifference{ Surface{sheet}; Delete; }{ Surface{disks[]}; Delete; };")
            surfaces = "metal[]"
        else:
            surfaces = "sheet"
        lines.append(f'Physical Surface("{sheet["id"]}") = {{{surfaces}}};')
    return "\n".join(lines)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--geo", choices=("baseline", "candidate"), help="Экспорт геометрии Gmsh выбранного варианта")
    args = parser.parse_args()
    model = study()
    print(gmsh_geometry(model, args.geo) if args.geo else json.dumps(model, indent=2, allow_nan=False))
