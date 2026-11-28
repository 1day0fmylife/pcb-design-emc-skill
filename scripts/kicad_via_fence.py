"""Инвентарь выбранных заземлённых переходных отверстий у прямой трассы."""

from collections import Counter
from math import dist, sqrt

if __package__:
    from .kicad_board import board_context_mismatches, board_evidence
else:
    from kicad_board import board_context_mismatches, board_evidence


def coordinates_mm(point, scale):
    return [coordinate / scale for coordinate in point]


def inspect_row(board, uuids, track, trace_layer, reference_layer, reference_net):
    scale = board["trace_geometry"]["units_per_mm"]
    vias = board["via_geometry"]["vias"]
    (x, y), (end_x, end_y) = track["segment"]
    dx, dy = end_x - x, end_y - y
    length_squared = dx * dx + dy * dy
    mm_denominator = sqrt(length_squared) * scale
    issues = []
    ordered = []
    sides = set()
    if len(uuids) < 2:
        issues.append({"reason": "insufficient_vias_for_pitch"})
    for uuid in uuids:
        item = board["items"].get(uuid)
        if item is None or item["kind"] != "PCB_VIA" or uuid not in vias:
            reason = "via_uuid_not_found" if item is None else "via_geometry_unavailable"
            if item is not None and item["kind"] != "PCB_VIA":
                reason = "not_a_via"
            issues.append({"uuid": uuid, "reason": reason})
            continue

        via = vias[uuid]
        center_x, center_y = via["center"]
        delta_x, delta_y = center_x - x, center_y - y
        along = dx * delta_x + dy * delta_y
        lateral = dx * delta_y - dy * delta_x
        side = "positive" if lateral > 0 else "negative" if lateral < 0 else "on_axis"
        sides.add(side)
        span = via["span_layers"]
        diameters = via["pad_diameters"]
        drill = via["drill"]
        row = {
            "uuid": uuid, "net": item.get("net"), "center_mm": coordinates_mm(via["center"], scale),
            "span_layers": span, "drill_diameter_mm": drill / scale if drill > 0 else None,
            "nominal_pad_diameters_mm": {layer: width / scale for layer, width in diameters.items()},
            "along_track_mm": along / mm_denominator, "signed_offset_mm": lateral / mm_denominator, "side": side,
        }
        if item.get("net") != reference_net:
            issues.append({"uuid": uuid, "reason": "via_reference_net_unconfirmed"})
        if trace_layer not in span or reference_layer not in span:
            issues.append({"uuid": uuid, "reason": "via_span_does_not_cover_layers"})
        if drill <= 0 or any(layer not in diameters for layer in span):
            issues.append({"uuid": uuid, "reason": "via_dimensions_unconfirmed"})
        if not 0 <= along <= length_squared:
            issues.append({"uuid": uuid, "reason": "via_outside_track_projection"})
        if side == "on_axis":
            issues.append({"uuid": uuid, "reason": "via_on_track_axis"})
        ordered.append((along, uuid, row))
    ordered.sort()
    if {"positive", "negative"} <= sides:
        issues.append({"reason": "row_on_both_sides_of_track"})
    if len({along for along, _, _ in ordered}) < len(ordered):
        issues.append({"reason": "coincident_track_projections"})
    pitch_steps = []
    if not issues:
        for (first_along, first, _), (second_along, second, _) in zip(ordered, ordered[1:]):
            pitch_steps.append({
                "via_uuids": [first, second],
                "along_track_mm": (second_along - first_along) / mm_denominator,
                "center_to_center_mm": dist(vias[first]["center"], vias[second]["center"]) / scale,
            })
    return {
        "status": "REVIEW_REQUIRED" if issues else "NOT_EVALUATED",
        "requested_uuids": uuids, "vias": [row for _, _, row in ordered],
        "pitch_steps": pitch_steps, "issues": issues,
    }


def inventory_via_fence(board, context):
    scope = context or {}
    issues = []
    report = {
        "report_type": "kicad_via_fence_inventory", "overall_status": "REVIEW_REQUIRED",
        "design_revision": scope.get("design_revision"), "trace_uuid": scope.get("trace_uuid"),
        "reference_net": scope.get("reference_net"), "reference_layer": scope.get("reference_layer"),
        "board": board_evidence(board, context), "track": None, "rows": {}, "issues": issues,
    }
    if board is None:
        issues.append("board_missing")
    if context is None:
        issues.append("context_missing")
    issues.extend(board_context_mismatches(board, context))
    if issues:
        return report
    if not context["rows"]:
        issues.append("row_scope_empty")
    used = Counter(uuid for uuids in context["rows"].values() for uuid in uuids)
    duplicates = sorted(uuid for uuid, count in used.items() if count > 1)
    if duplicates:
        raise ValueError(f"Повтор UUID в рядах via fence — {', '.join(duplicates)}")

    uuid = context["trace_uuid"]
    geometry = board["trace_geometry"]
    track = geometry["tracks"].get(uuid)
    item = board["items"].get(uuid, {})
    if not track or track["width"] <= 0 or track["segment"][0] == track["segment"][1]:
        issues.append("straight_track_geometry_unconfirmed")
        return report
    layers = [layer for layer in item.get("layers", ()) if layer.endswith(".Cu")]
    if len(layers) != 1 or not item.get("net"):
        issues.append("track_net_or_layer_unconfirmed")
        return report
    layer, = layers
    reference_layer, reference_net = context["reference_layer"], context["reference_net"]
    scale = geometry["units_per_mm"]
    start, end = track["segment"]
    report["track"] = {
        "uuid": uuid, "net": item["net"], "layer": layer, "width_mm": track["width"] / scale,
        "start_mm": coordinates_mm(start, scale), "end_mm": coordinates_mm(end, scale),
        "length_mm": dist(start, end) / scale,
    }
    if reference_layer == layer or reference_layer not in board["via_geometry"]["copper_layers"]:
        issues.append("reference_layer_unconfirmed")
    if reference_net == item["net"]:
        issues.append("reference_net_matches_track")

    for name, uuids in sorted(context["rows"].items()):
        report["rows"][name] = inspect_row(board, uuids, track, layer, reference_layer, reference_net)
    if not issues and all(row["status"] == "NOT_EVALUATED" for row in report["rows"].values()):
        report["overall_status"] = "NOT_EVALUATED"
    return report
