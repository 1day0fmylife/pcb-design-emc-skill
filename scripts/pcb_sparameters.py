"""Сравнение модулей S-параметров двух четырёхпортовых вариантов."""

from decimal import Decimal, InvalidOperation
from hashlib import sha256
from math import hypot, isfinite, log10


FREQUENCY_EXPONENTS = {"HZ": 0, "KHZ": 3, "MHZ": 6, "GHZ": 9}
# S-parameters for excitation at port 1. Four-port Touchstone stores rows.
PARAMETERS = ("S11", "S21", "S31", "S41")


def frequency_hz(token, exponent=0):
    try:
        value = Decimal(token)
        if value.is_finite():
            sign, digits, power = value.as_tuple()
            value = Decimal((sign, digits, power + exponent))
        if not value.is_finite() or not isfinite(float(value)) or value < 0:
            raise ValueError
    except (InvalidOperation, OverflowError, ValueError) as error:
        raise ValueError(f"Недопустимая частота {token}") from error
    return value


def magnitude_db(first, second, representation):
    if not isfinite(first) or not isfinite(second):
        raise ValueError("S-параметры должны быть конечными числами")
    if representation == "DB":
        return first
    magnitude = hypot(first, second) if representation == "RI" else first
    if magnitude < 0 or not isfinite(magnitude):
        raise ValueError("Недопустимый модуль S-параметра")
    return 20 * log10(magnitude) if magnitude else None


def read_s4p(path):
    if path.suffix.lower() != ".s4p":
        raise ValueError(f"{path} — требуется четырёхпортовый файл .s4p")
    content = path.read_bytes()
    settings = None
    samples = {}
    row_index = 0
    for number, line in enumerate(content.decode("utf-8-sig").splitlines(), 1):
        line = line.partition("!")[0].strip()
        if not line:
            continue
        try:
            if line.startswith("#"):
                if len(line[1:].split()) != 5:
                    raise ValueError("Требуется явная строка # UNIT S RI|MA|DB R IMPEDANCE")
                unit, parameter, representation, reference, impedance = line[1:].upper().split()
                if (settings is not None or unit not in FREQUENCY_EXPONENTS or parameter != "S"
                        or representation not in {"RI", "MA", "DB"} or reference != "R"):
                    raise ValueError("Требуется одна строка # UNIT S RI|MA|DB R IMPEDANCE")
                impedance = float(impedance)
                if not isfinite(impedance) or impedance <= 0:
                    raise ValueError("Опорное сопротивление должно быть конечным и положительным")
                settings = unit, representation, impedance
                continue
            if settings is None:
                raise ValueError("Требуется строка параметров Touchstone 1.x")
            tokens = line.split()
            if len(tokens) != (8 if row_index else 9):
                raise ValueError("Требуются четыре строки на частоту и четыре пары в каждой строке")
            if row_index == 0:
                frequency = frequency_hz(tokens.pop(0), FREQUENCY_EXPONENTS[settings[0]])
                if samples and frequency <= next(reversed(samples)):
                    raise ValueError("Частоты должны строго возрастать")
                samples[frequency] = {}
            values = list(map(float, tokens))
            row_db = [magnitude_db(a, b, settings[1]) for a, b in zip(values[::2], values[1::2])]
            samples[frequency][PARAMETERS[row_index]] = row_db[0]
            row_index = (row_index + 1) % 4
        except ValueError as error:
            raise ValueError(f"{path}:{number} — {error}") from error
    if not samples or row_index:
        raise ValueError(f"{path} — отсутствуют полные частотные точки")
    return {"source": str(path), "sha256": sha256(content).hexdigest(), "reference_ohm": settings[2],
            "samples": samples}


def compare_s4p(baseline, candidate, band, revision):
    start, end = (frequency_hz(value) for value in band)
    if start >= end:
        raise ValueError("Начало полосы должно быть ниже её конца")
    report = {
        "report_type": "pcb_sparameter_comparison", "rule_id": "PCB-HS-002",
        "overall_status": "REVIEW_REQUIRED", "design_revision": revision,
        "band_hz": [str(start), str(end)], "issues": [], "samples": [],
    }
    grids = []
    for label, sweep in (("baseline", baseline), ("candidate", candidate)):
        report[label] = {key: sweep[key] for key in ("source", "sha256", "reference_ohm")}
        grid = [frequency for frequency in sweep["samples"] if start <= frequency <= end]
        grids.append(grid)
        if not grid or grid[0] != start or grid[-1] != end:
            report["issues"].append({"reason": "band_endpoints_unavailable", "input": label})
    if baseline["reference_ohm"] != candidate["reference_ohm"]:
        report["issues"].append({"reason": "reference_impedance_mismatch"})
    if grids[0] != grids[1]:
        report["issues"].append({"reason": "frequency_grid_mismatch"})
    if report["issues"]:
        return report
    for frequency in grids[0]:
        first, second = baseline["samples"][frequency], candidate["samples"][frequency]
        delta = {}
        for key in PARAMETERS:
            change = second[key] - first[key] if first[key] is not None and second[key] is not None else None
            delta[key] = change if change is not None and isfinite(change) else None
        report["samples"].append({"frequency_hz": str(frequency), "baseline_db": first,
                                  "candidate_db": second, "change_db": delta})
    if not (revision or "").strip():
        report["issues"].append({"reason": "design_revision_missing"})
    else:
        report["overall_status"] = "NOT_EVALUATED"
    return report
