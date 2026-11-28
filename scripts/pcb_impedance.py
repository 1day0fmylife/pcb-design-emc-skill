"""Квазистатические оценки поперечных сечений одиночной линии."""

from math import exp, hypot, isfinite, log, log1p, pi, sqrt, tanh, ulp


RULE_ID = "PCB-HS-001"
VACUUM_IMPEDANCE_OHM = 120 * pi
MODEL_REFERENCES = {
    "microstrip": "https://doi.org/10.1109/MWSYM.1980.1124303",
    "grounded_coplanar": "https://doi.org/10.1109/TMTT.1987.1133637",
}


def microstrip(width_ratio, relative_permittivity):
    # Hammerstad–Jensen, quasi-static limit with zero conductor thickness.
    width_fourth = width_ratio ** 4
    a = 1 + log((width_fourth + (width_ratio / 52) ** 2) / (width_fourth + 0.432)) / 49
    a += log1p((width_ratio / 18.1) ** 3) / 18.7
    b = 0.564 * ((relative_permittivity - 0.9) / (relative_permittivity + 3)) ** 0.053
    effective = (relative_permittivity + 1) / 2
    effective += (relative_permittivity - 1) / 2 * (1 + 10 / width_ratio) ** (-a * b)
    correction = 6 + (2 * pi - 6) * exp(-((30.666 / width_ratio) ** 0.7528))
    air_impedance = VACUUM_IMPEDANCE_OHM / (2 * pi) * log(correction / width_ratio + hypot(1, 2 / width_ratio))
    return air_impedance / sqrt(effective), effective


def agm_with_one(value):
    arithmetic, geometric = 1.0, value
    while arithmetic - geometric > 2 * ulp(arithmetic):
        arithmetic, geometric = (arithmetic + geometric) / 2, sqrt(arithmetic * geometric)
    return (arithmetic + geometric) / 2


def elliptic_ratio(modulus):
    # K(k) / K(k′) from the arithmetic-geometric mean representation of K.
    if not 0 < modulus < 1:
        raise ValueError("Эллиптический модуль вне численного диапазона")
    complement = sqrt((1 - modulus) * (1 + modulus))
    return agm_with_one(modulus) / agm_with_one(complement)


def grounded_coplanar(width_ratio, gap_ratio, relative_permittivity):
    # Ghione–Naldi, conductor-backed symmetric coplanar cross section.
    full_width_ratio = width_ratio + 2 * gap_ratio
    air = elliptic_ratio(width_ratio / full_width_ratio)
    substrate = elliptic_ratio(tanh(pi * width_ratio / 4) / tanh(pi * full_width_ratio / 4))
    effective = 1 + (relative_permittivity - 1) * (substrate / (air + substrate))
    impedance = VACUUM_IMPEDANCE_OHM / (2 * (air + substrate) * sqrt(effective))
    return impedance, effective


def estimate_impedance(section):
    section = section or {}
    dimension_keys = ("trace_width_mm", "height_to_reference_mm", "coplanar_gap_mm", "relative_permittivity")
    required = ("design_revision", *dimension_keys, "geometry_source", "dielectric_source")
    missing = [key for key in required if section.get(key) is None]
    report = {
        "report_type": "pcb_impedance_cross_section_estimate", "rule_id": RULE_ID,
        "overall_status": "REVIEW_REQUIRED", "design_revision": section.get("design_revision"),
        "geometry_source": section.get("geometry_source"), "dielectric_source": section.get("dielectric_source"),
        "dimensions": {key: section.get(key) for key in dimension_keys},
        "model_scope": ["single_ended", "uniform_cross_section", "quasi_static_lossless", "zero_thickness_conductors",
                        "single_dielectric_with_air_above", "continuous_reference_plane",
                        "symmetric_equipotential_coplanar_ground"],
        "missing_inputs": missing, "issues": [], "estimates": {}, "change_ohm": None,
    }
    try:
        values = {key: float(section[key]) for key in dimension_keys if section.get(key) is not None}
    except (ValueError, OverflowError):
        return report | {"issues": [{"reason": "numeric_range_unavailable"}], "dimensions": {}}
    for key, value in values.items():
        if not isfinite(value):
            report["dimensions"][key] = None
            report["issues"].append({"reason": "nonfinite_dimension", "field": key})
    if len(values) != len(dimension_keys) or report["issues"]:
        return report

    width, height, gap, permittivity = (values[key] for key in dimension_keys)
    try:
        strip = microstrip(width / height, permittivity)
        coplanar = grounded_coplanar(width / height, gap / height, permittivity)
    except (ValueError, OverflowError, ZeroDivisionError):
        return report | {"issues": [{"reason": "numeric_range_unavailable"}]}
    if not all(isfinite(value) and value > 0 for value in (*strip, *coplanar)):
        return report | {"issues": [{"reason": "numeric_range_unavailable"}]}
    for model, (impedance, effective) in (("microstrip", strip), ("grounded_coplanar", coplanar)):
        report["estimates"][model] = {
            "characteristic_impedance_ohm": impedance, "effective_permittivity": effective,
            "model_reference": MODEL_REFERENCES[model],
        }
    change = coplanar[0] - strip[0]
    # Added ideal grounded boundaries cannot reduce the capacitance of the same
    # electrostatic problem. Separate approximations can disagree at wide gaps.
    if change > 0:
        return report | {"change_ohm": change, "issues": [{"reason": "comparison_not_resolved_by_models"}]}
    status = "REVIEW_REQUIRED" if missing else "NOT_EVALUATED"
    return report | {"overall_status": status, "change_ohm": change}
