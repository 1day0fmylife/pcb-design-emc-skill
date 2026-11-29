"""Экспорт учебной постановки via fence A/B в JSON через stdout."""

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


if __name__ == "__main__":
    print(json.dumps(study(), indent=2, allow_nan=False))
