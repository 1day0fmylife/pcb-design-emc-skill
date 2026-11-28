"""Инвентарь объектов KiCad PCB по UUID через локальный pcbnew."""

from collections import Counter
from hashlib import sha256
from itertools import chain
from math import atan2, degrees

if __package__:
    from .kicad_stackup import collect_stackup
    from .pcb_arcs import arc_chords, arc_from_points
else:
    from kicad_stackup import collect_stackup
    from pcb_arcs import arc_chords, arc_from_points


NIL_UUID = "00000000-0000-0000-0000-000000000000"
TRACE_KINDS = {"PCB_TRACK", "PCB_ARC"}


def read_board_inventory(path, *, stackup_only=False, edge_traces=None, gap_traces=None, via_uuids=None):
    if path.suffix.lower() != ".kicad_pcb":
        raise ValueError("Для инвентаризации укажите файл .kicad_pcb")
    try:
        import pcbnew
    except ImportError as error:
        raise ValueError("Для чтения PCB нужен модуль pcbnew из локальной установки KiCad") from error

    document = path.read_bytes()
    digest = sha256(document).hexdigest()
    try:
        board = pcbnew.PCB_IO_KICAD_SEXPR().LoadBoard(str(path.resolve()), None)
        if board is None:
            raise ValueError(f"KiCad не загрузил плату {path}")
        engine_version = pcbnew.Version()
        if stackup_only:
            copper_layers = [str(board.GetStandardLayerName(layer)) for layer in board.GetEnabledLayers().CuStack()]
            inventory = {
                "report_type": "kicad_stackup_inventory",
                "file_format_version": board.GetFileFormatVersionAtLoad(),
                "stackup": collect_stackup(document, copper_layers),
            }
        else:
            inventory = {"report_type": "kicad_board_inventory"} | collect_objects(board, pcbnew)
            if edge_traces is not None:
                inventory["edge_geometry"] = collect_edge_geometry(board, pcbnew, set(edge_traces))
            if gap_traces is not None:
                inventory["trace_geometry"] = collect_trace_geometry(board, pcbnew, gap_traces)
            if via_uuids is not None:
                inventory["via_geometry"] = collect_via_geometry(board, via_uuids)
    except (AttributeError, RuntimeError, TypeError) as error:
        raise ValueError(f"Ошибка чтения {path} через pcbnew — {error}") from error

    if sha256(path.read_bytes()).hexdigest() != digest:
        raise ValueError(f"Файл {path} изменился во время чтения PCB")
    return {
        "source": str(path),
        "board_sha256": digest,
        "pcbnew_version": engine_version,
    } | inventory


def pad_hole(pad, pcbnew):
    attributes = {pcbnew.PAD_ATTRIB_PTH: "PTH", pcbnew.PAD_ATTRIB_NPTH: "NPTH"}
    kind = attributes.get(pad.GetAttribute())
    if kind is None:
        return None
    size = pad.GetDrillSize()
    if size.x <= 0 or size.y <= 0:
        return None
    shapes = {pcbnew.PAD_DRILL_SHAPE_CIRCLE: "circle", pcbnew.PAD_DRILL_SHAPE_OBLONG: "oblong"}
    shape = shapes.get(pad.GetDrillShape())
    x_mm, y_mm = pcbnew.ToMM(size)
    hole = {"kind": kind, "shape": shape, "x_mm": x_mm, "y_mm": y_mm}
    get_hole_shape = getattr(pad, "GetEffectiveHoleShape", None)
    effective = get_hole_shape() if get_hole_shape is not None else None
    get_segment = getattr(effective, "GetSeg", None)
    if get_segment is not None:
        segment = get_segment()
        hole["center_mm"] = {
            "x": pcbnew.ToMM(segment.A.x + segment.B.x) / 2,
            "y": pcbnew.ToMM(segment.A.y + segment.B.y) / 2,
        }
        if shape == "oblong" and (segment.A.x != segment.B.x or segment.A.y != segment.B.y):
            angle = degrees(atan2(segment.B.y - segment.A.y, segment.B.x - segment.A.x))
            hole["axis_angle_deg"] = angle % 180
    return hole


def pad_electrical(pad, pcbnew):
    if not pad.IsOnCopperLayer():
        return False
    if pad.GetAttribute() != pcbnew.PAD_ATTRIB_NPTH:
        return True
    no_copper = getattr(pad, "IsNPTHWithNoCopper", None)
    return not no_copper() if no_copper is not None else None


def point_iu(vector):
    return vector.x, vector.y


def segment_iu(item):
    return point_iu(item.GetStart()), point_iu(item.GetEnd())


def collect_edge_geometry(board, pcbnew, trace_uuids):
    segments = []
    circles = []
    arcs = []
    issues = []
    footprint_edges = []
    footprint_graphics = chain.from_iterable(footprint.GraphicalItems() for footprint in board.GetFootprints())
    drawings = ((item, True) for item in board.GetDrawings())
    footprint_drawings = ((item, False) for item in footprint_graphics)
    for item, board_level in chain(drawings, footprint_drawings):
        if item.GetLayer() != pcbnew.Edge_Cuts:
            continue
        uuid = str(item.m_Uuid.AsString()).lower()
        if not board_level:
            footprint_edges.append(uuid)
        if not uuid or uuid == NIL_UUID:
            issues.append({"reason": "outline_uuid_missing"})
        elif item.GetClass() == "PCB_SHAPE" and item.GetShape() == pcbnew.SHAPE_T_SEGMENT:
            segments.append((uuid, segment_iu(item)))
        elif item.GetClass() == "PCB_SHAPE" and item.GetShape() == pcbnew.SHAPE_T_RECT and hasattr(item, "GetRectCorners"):
            corners = [point_iu(corner) for corner in item.GetRectCorners()]
            if len(corners) == 4:
                segments.extend((uuid, edge) for edge in zip(corners, corners[1:] + corners[:1]))
            else:
                issues.append({"reason": "invalid_outline_rectangle", "uuid": uuid})
        elif (
            board_level and item.GetClass() == "PCB_SHAPE"
            and item.GetShape() == getattr(pcbnew, "SHAPE_T_CIRCLE", None)
            and hasattr(item, "GetCenter") and hasattr(item, "GetRadius")
        ):
            center = point_iu(item.GetCenter())
            if center == point_iu(item.GetEnd()):
                issues.append({"reason": "zero_radius_outline_circle", "uuid": uuid})
            else:
                circles.append((uuid, (center, item.GetRadius())))
        elif (
            board_level and item.GetClass() == "PCB_SHAPE"
            and item.GetShape() == getattr(pcbnew, "SHAPE_T_ARC", None) and hasattr(item, "GetArcMid")
        ):
            start, end = segment_iu(item)
            arc = arc_from_points(start, point_iu(item.GetArcMid()), end)
            approximation = arc_chords(arc, pcbnew.FromMM(1)) if arc is not None else None
            if approximation is None:
                issues.append({"reason": "invalid_outline_arc", "uuid": uuid})
            else:
                chords, error = approximation
                arcs.append((uuid, {"curve": arc, "chords": chords, "error": error}))
        else:
            issues.append({"reason": "unsupported_outline_shape", "uuid": uuid})

    if (circles or arcs) and not issues and footprint_edges:
        reason = "footprint_outline_with_arcs_unconfirmed" if arcs else "footprint_outline_with_circles_unconfirmed"
        issues.append({"reason": reason, "edge_uuids": footprint_edges})
    return {
        "outline_segments": segments, "outline_circles": circles, "outline_arcs": arcs, "outline_issues": issues,
    } | collect_trace_geometry(board, pcbnew, trace_uuids)


def collect_trace_geometry(board, pcbnew, trace_uuids):
    tracks = {}
    for item in board.GetTracks():
        if item.GetClass() != "PCB_TRACK":
            continue
        uuid = str(item.m_Uuid.AsString()).lower()
        if uuid in trace_uuids:
            tracks[uuid] = {"segment": segment_iu(item), "width": item.GetWidth()}
    return {"tracks": tracks, "units_per_mm": pcbnew.FromMM(1)}


def collect_via_geometry(board, via_uuids):
    copper = list(board.GetEnabledLayers().CuStack())
    names = {layer: str(board.GetStandardLayerName(layer)) for layer in copper}
    positions = {layer: index for index, layer in enumerate(copper)}
    vias = {}
    for item in board.GetTracks():
        if item.GetClass() != "PCB_VIA":
            continue
        uuid = str(item.m_Uuid.AsString()).lower()
        if uuid not in via_uuids:
            continue
        top, bottom = positions.get(item.TopLayer()), positions.get(item.BottomLayer())
        layers = copper[top:bottom + 1] if top is not None and bottom is not None and top < bottom else []
        diameters = {}
        try:
            diameters = {names[layer]: width for layer in layers if (width := item.GetWidth(layer)) > 0}
        except TypeError:
            # Some pcbnew versions expose the width only without a layer argument.
            pass
        vias[uuid] = {
            "center": point_iu(item.GetPosition()), "drill": item.GetDrill(),
            "span_layers": [names[layer] for layer in layers], "pad_diameters": diameters,
        }
    return {"copper_layers": list(names.values()), "vias": vias}


def trace_scope_blockers(board, context, revision):
    blockers = []
    if board is None:
        blockers.append("board_missing")
    if context is None:
        blockers.append("context_missing")
    elif not (revision or "").strip() or context["design_revision"] != revision:
        blockers.append("design_revision_unconfirmed")
    if not (context or {}).get("mode"):
        blockers.append("mode_missing")
    if not (context or {}).get("items"):
        blockers.append("trace_scope_empty")
    return blockers + board_context_mismatches(board, context)


def board_context_mismatches(board, context):
    blockers = []
    if board is None or context is None:
        return blockers
    source = context["board_source"].replace("\\", "/").rsplit("/", 1)[-1]
    name = board["source"].replace("\\", "/").rsplit("/", 1)[-1]
    if source != name:
        blockers.append("board_source_mismatch")
    if context.get("board_sha256", board["board_sha256"]) != board["board_sha256"]:
        blockers.append("board_sha256_mismatch")
    return blockers


def board_evidence(board, context):
    if board is None:
        return None
    evidence = {key: board[key] for key in ("source", "board_sha256", "pcbnew_version")}
    evidence["sha256_verified_against_context"] = (context or {}).get("board_sha256") == board["board_sha256"]
    return evidence


def footprint_library_id(footprint):
    get_id = getattr(footprint, "GetFPID", None)
    library_id = get_id() if get_id is not None else None
    get_library = getattr(library_id, "GetLibNickname", None)
    get_name = getattr(library_id, "GetLibItemName", None)
    if get_library is not None and get_name is not None:
        library, name = str(get_library()), str(get_name())
        if library and name:
            return f"{library}:{name}"
    return None


def collect_objects(board, pcbnew):
    layers = {
        layer: str(board.GetStandardLayerName(layer))
        for layer in board.GetEnabledLayers().Seq()
    }
    items = {}
    skipped = Counter()

    def add(item, refdes=None, footprint_uuid=None, pad_number=None):
        kind = str(item.GetClass())
        uuid = str(item.m_Uuid.AsString()).lower()
        if not uuid or uuid == NIL_UUID:
            skipped[kind] += 1
            return
        if uuid in items:
            raise ValueError(f"Повтор UUID {uuid} у объектов платы")

        row = {
            "kind": kind,
            "layers": [layers[layer] for layer in item.GetLayerSet().Seq() if layer in layers],
        }
        get_net = getattr(item, "GetNetname", None)
        if get_net is not None and (net := str(get_net())):
            row["net"] = net
        if refdes:
            row["refdes"] = refdes
        if footprint_uuid:
            row["footprint_uuid"] = footprint_uuid
        if kind == "FOOTPRINT":
            row["board_only"] = bool(item.IsBoardOnly())
            if library_id := footprint_library_id(item):
                row["library_id"] = library_id
        if kind in TRACE_KINDS:
            get_width = getattr(item, "GetWidth", None)
            if get_width is not None and (width := get_width()) > 0:
                row["width_mm"] = pcbnew.ToMM(width)
        if pad_number is not None:
            row["pad_number"] = pad_number
            row["electrical"] = pad_electrical(item, pcbnew)
            hole = pad_hole(item, pcbnew)
            if hole is not None:
                row["hole"] = hole
            if "net" in row and item.GetNetCode() > 0:
                # KiCad keeps the full, unescaped name inside brackets. GetDisplayNetname
                # can shorten a name from the root sheet, so retain the full form here.
                label = str(item.GetNetnameMsg())
                if label.startswith("[") and label.endswith("]"):
                    row["netlist_name"] = label[1:-1]
        items[uuid] = row
        return uuid

    for item in chain(board.GetTracks(), board.Zones(), board.GetDrawings()):
        add(item)
    for footprint in board.GetFootprints():
        refdes = str(footprint.GetReference())
        parent = add(footprint, refdes)
        for pad in footprint.Pads():
            add(pad, refdes, parent, str(pad.GetNumber()))
        for item in chain(footprint.GetFields(), footprint.GraphicalItems(), footprint.Zones()):
            add(item, refdes, parent)

    nets = sorted(name for net in board.GetNetInfo().NetsByName() if (name := str(net)))
    return {
        "file_format_version": board.GetFileFormatVersionAtLoad(),
        "copper_layer_count": board.GetCopperLayerCount(),
        "layers": list(layers.values()),
        "nets": nets,
        "item_counts": dict(sorted(Counter(row["kind"] for row in items.values()).items())),
        "skipped_without_uuid": dict(sorted(skipped.items())),
        "items": dict(sorted(items.items())),
    }
