"""Экспорт учебной постановки via fence A/B в JSON или Gmsh через stdout."""

import argparse
import json
from math import isfinite


OUTSIDE_MESH_MM = 0.8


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


def gmsh_geometry(model, variant, air_height=None, lumped_ports=False, air_side_margin=0,
                  local_mesh_mm=None, port_width_mm=None):
    """Сгенерировать геометрию проводников, диэлектрика и опционального воздуха в миллиметрах."""
    dielectric = model["dielectric"]
    xmin, ymin, zmin = dielectric["min_xyz"]
    xmax, ymax, zmax = dielectric["max_xyz"]
    height = zmax - zmin
    air_ymin, air_ymax = ymin - air_side_margin, ymax + air_side_margin
    radius = model["via_model"]["drill_diameter"] / 2
    centers = model["variants"][variant]["via_centers_xy"]
    sheets = (model["reference_plane"], *model["upper_strips"])
    lines = [
        'SetFactory("OpenCASCADE");',
        "// Coordinates in mm. Geometry only.",
        "substrate = newv;",
        f"Box(substrate) = {{{xmin}, {ymin}, {zmin}, {xmax-xmin}, {ymax-ymin}, {height}}};",
        "drills[] = {};",
        "sheets[] = {};",
    ]
    for x, y in centers:
        lines.extend([
            "drill = newv;",
            f"Cylinder(drill) = {{{x}, {y}, {zmin}, 0, 0, {height}, {radius}}};",
            "drills[] += {drill};",
        ])
    drill_delete = "Delete;" if air_height is None else ""
    lines.append(
        f"dielectric[] = BooleanDifference{{ Volume{{substrate}}; Delete; }}{{ Volume{{drills[]}}; {drill_delete} }};"
    )
    # The lower plane and barrel walls already exist on the drilled solid.
    # Imprint the top strips onto the solid; clipped hole openings stay on its boundary.
    for sheet in model["upper_strips"]:
        x1, x2 = sheet["x"]
        y1, y2 = sheet["y"]
        z = sheet["z"]
        lines.extend([
            "sheet = news;",
            f"Rectangle(sheet) = {{{x1}, {y1}, {z}, {x2-x1:.12g}, {y2-y1:.12g}}};",
            "disks[] = {};",
        ])
        for x, y in centers:
            if x1 <= x - radius and x + radius <= x2 and y1 <= y - radius and y + radius <= y2:
                lines.extend([
                    "disk = news;",
                    f"Disk(disk) = {{{x}, {y}, {z}, {radius}, {radius}}};",
                    "disks[] += {disk};",
                ])
        lines.extend([
            "If (#disks[] > 0)",
            "  metal[] = BooleanDifference{ Surface{sheet}; Delete; }{ Surface{disks[]}; Delete; };",
            "  sheets[] += {metal[]};",
            "Else",
            "  sheets[] += {sheet};",
            "EndIf",
        ])
    patches = []
    if lumped_ports:
        strips = {strip["id"]: strip for strip in model["upper_strips"]}
        for port in model["ports"]:
            x = port["x"]
            y1, y2 = strips[port["strip"]]["y"]
            if port_width_mm is not None:
                inset = (y2 - y1 - port_width_mm) / 2
                y1, y2 = y1 + inset, y2 - inset
            patches.append((f'port_{port["number"]}', (x, y1, zmin, x, y2, zmax)))
            lines.extend([
                "patch = news;",
                f"Rectangle(patch) = {{{x}, {y1}, {zmin}, {height}, {y2-y1:.12g}}};",
                f"Rotate {{{{0, 1, 0}}, {{{x}, {y1}, {zmin}}}, -Pi/2}} {{ Surface{{patch}}; }}",
                "sheets[] += {patch};",
            ])
    # OCC bounding boxes include numerical padding. This margin is for entity lookup in mm.
    margin = 1e-5
    volumes = "dielectric[]"
    if air_height is not None:
        lines.extend([
            "upper_air = newv;",
            f"Box(upper_air) = {{{xmin}, {air_ymin}, {zmax}, {xmax-xmin}, {air_ymax-air_ymin}, {air_height}}};",
        ])
        volumes += ", drills[], upper_air"
    lines.extend([
        f"fragments[] = BooleanFragments{{ Volume{{{volumes}}}; Delete; }}{{ Surface{{sheets[]}}; Delete; }};",
        "substrate_parts[] = Volume{:};",
    ])
    if air_height is not None:
        top = zmax + air_height
        lines.extend([
            entity_query("air_parts", "Volume", (xmin, air_ymin, zmax, xmax, air_ymax, top), margin),
            "lower_openings[] = {};",
            "upper_openings[] = {};",
        ])
        for x, y in centers:
            left, right = x - radius, x + radius
            bottom, top_y = y - radius, y + radius
            bore = (left, bottom, zmin, right, top_y, zmax)
            lines.extend([
                entity_query("bore", "Volume", bore, margin),
                "air_parts[] += {bore[]};",
                entity_query("opening", "Surface", (left, bottom, zmin, right, top_y, zmin), margin),
                "lower_openings[] += {opening[]};",
                entity_query("opening", "Surface", (left, bottom, zmax, right, top_y, zmax), margin),
                "upper_openings[] += {opening[]};",
            ])
        lines.extend([
            "substrate_parts[] -= {air_parts[]};",
            'Physical Volume("air") = {air_parts[]};',
            'Physical Surface("via_openings") = {lower_openings[]};',
        ])
        if patches:
            lines.append("port_patches[] = {};")
            for name, bounds in patches:
                lines.extend([
                    entity_query("patch_faces", "Surface", bounds, margin),
                    f'Physical Surface("{name}") = {{patch_faces[]}};',
                    "port_patches[] += {patch_faces[]};",
                ])
        for name, x in (("port_near", xmin), ("port_far", xmax)):
            lines.append(entity_query("port", "Surface", (x, air_ymin, zmin, x, air_ymax, top), margin))
            if patches:
                lines.append("port[] -= {port_patches[]};")
            lines.append(f'Physical Surface("{name}") = {{port[]}};')
        lines.extend([
            entity_query("outer_air", "Surface", (xmin, air_ymin, top, xmax, air_ymax, top), margin),
            "outer_substrate[] = {};",
        ])
        for y, air_y in ((ymin, air_ymin), (ymax, air_ymax)):
            lines.extend([
                entity_query("side", "Surface", (xmin, air_y, zmax, xmax, air_y, top), margin),
                "outer_air[] += {side[]};",
                entity_query("side", "Surface", (xmin, y, zmin, xmax, y, zmax), margin),
                "outer_substrate[] += {side[]};",
            ])
            if air_side_margin:
                start, end = sorted((y, air_y))
                lines.extend([
                    entity_query("overhang", "Surface", (xmin, start, zmax, xmax, end, zmax), margin),
                    "outer_air[] += {overhang[]};",
                ])
        lines.extend([
            'Physical Surface("outer_air") = {outer_air[]};',
            'Physical Surface("outer_substrate") = {outer_substrate[]};',
        ])
    lines.append('Physical Volume("substrate") = {substrate_parts[]};')
    for sheet in sheets:
        x1, x2 = sheet["x"]
        y1, y2 = sheet["y"]
        z = sheet["z"]
        lines.append(entity_query("metal", "Surface", (x1, y1, z, x2, y2, z), margin))
        if air_height is not None:
            openings = "lower_openings" if z == zmin else "upper_openings"
            lines.append(f"metal[] -= {{{openings}[]}};")
        lines.append(f'Physical Surface("{sheet["id"]}") = {{metal[]}};')
    lines.append("barrels[] = {};")
    for x, y in centers:
        lines.extend([
            entity_query("walls", "Surface", (x - radius, y - radius, zmin, x + radius, y + radius, zmax), margin),
            "barrels[] += {walls[]};",
        ])
    if air_height is not None:
        lines.append("barrels[] -= {lower_openings[], upper_openings[]};")
    lines.append('Physical Surface("via_barrels") = {barrels[]};')
    if local_mesh_mm is not None:
        lines.extend([
            "Field[1] = Box;",
            f"Field[1].VIn = {local_mesh_mm};",
            f"Field[1].VOut = {OUTSIDE_MESH_MM};",
            "Field[1].XMin = -0.1;",
            "Field[1].XMax = 20.1;",
            "Field[1].YMin = -1.5;",
            "Field[1].YMax = 1.5;",
            "Field[1].ZMin = -0.05;",
            "Field[1].ZMax = 0.31;",
            "Field[1].Thickness = 0.3;",
            "Background Field = 1;",
            "Mesh.MeshSizeFromPoints = 0;",
            "Mesh.MeshSizeFromCurvature = 0;",
            "Mesh.MeshSizeExtendFromBoundary = 0;",
        ])
    return "\n".join(lines)


def entity_query(name, kind, bounds, margin):
    expanded = tuple(value - margin for value in bounds[:3]) + tuple(value + margin for value in bounds[3:])
    box = ", ".join(f"{value:.12g}" for value in expanded)
    return f"{name}[] = {kind} In BoundingBox {{{box}}};"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--geo", choices=("baseline", "candidate"), help="Экспорт геометрии Gmsh выбранного варианта")
    parser.add_argument("--air-height-mm", type=float, help="Высота области воздуха над платой для экспорта Gmsh")
    parser.add_argument("--lumped-ports", action="store_true", help="Четыре площадки между трассами и нижней плоскостью")
    parser.add_argument("--air-side-margin-mm", type=float, default=0, help="Боковой вылет верхней области воздуха")
    parser.add_argument("--local-mesh-mm", type=float, help="Целевой шаг в области портов, зазоров и отверстий")
    parser.add_argument("--port-width-mm", type=float, help="Ширина площадки возбуждения по Y в миллиметрах")
    args = parser.parse_args()
    model = study()
    if args.port_width_mm is not None:
        if not args.lumped_ports:
            parser.error("--port-width-mm требует --lumped-ports")
        signals = {port["strip"] for port in model["ports"]}
        max_width = min(strip["y"][1] - strip["y"][0]
                        for strip in model["upper_strips"] if strip["id"] in signals)
        if not isfinite(args.port_width_mm) or not 0 < args.port_width_mm <= max_width:
            parser.error(f"--port-width-mm должен быть положительным и не превышать ширину трассы {max_width:g} мм")
    if args.local_mesh_mm is not None:
        if not args.geo:
            parser.error("--local-mesh-mm требует --geo")
        if not isfinite(args.local_mesh_mm) or not 0 < args.local_mesh_mm <= OUTSIDE_MESH_MM:
            parser.error(f"--local-mesh-mm должен быть больше нуля и не превышать внешний шаг {OUTSIDE_MESH_MM} мм")
    if args.air_side_margin_mm:
        if args.air_height_mm is None:
            parser.error("--air-side-margin-mm требует --air-height-mm")
        if not isfinite(args.air_side_margin_mm) or args.air_side_margin_mm < 0:
            parser.error("--air-side-margin-mm должен быть конечным и неотрицательным")
    if args.lumped_ports and args.air_height_mm is None:
        parser.error("--lumped-ports требует --air-height-mm")
    if args.air_height_mm is not None:
        if not args.geo:
            parser.error("--air-height-mm требует --geo")
        if not isfinite(args.air_height_mm) or args.air_height_mm <= 0:
            parser.error("--air-height-mm должен быть положительным конечным числом")
    if args.geo:
        print(gmsh_geometry(model, args.geo, args.air_height_mm, args.lumped_ports,
                            args.air_side_margin_mm, args.local_mesh_mm, args.port_width_mm))
    else:
        print(json.dumps(model, indent=2, allow_nan=False))
