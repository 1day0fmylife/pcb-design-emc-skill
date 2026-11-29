"""Собрать четыре колонки port-S.csv из Palace в Touchstone 1.x."""

import argparse
import csv
from decimal import Decimal, InvalidOperation
from math import isfinite
from pathlib import Path
import sys

from via_fence_ab import study


PORTS = range(1, 5)
FREQUENCY = "f (GHz)"


def scattering_column(path, source_port):
    pairs = [(f"|S[{receiver}][{source_port}]| (dB)",
              f"arg(S[{receiver}][{source_port}]) (deg.)") for receiver in PORTS]
    expected = {FREQUENCY, *(name for pair in pairs for name in pair)}
    samples = {}
    with path.open(encoding="utf-8-sig", newline="") as stream:
        data = csv.reader(stream)
        header = [field.strip() for field in next(data, [])]
        if set(header) != expected or len(header) != len(expected):
            raise ValueError(f"{path} — ожидаются четыре пары S-параметров для возбуждения порта {source_port}")
        for line, fields in enumerate(data, 2):
            try:
                if len(fields) != len(header):
                    raise ValueError("неполная строка данных")
                row = dict(zip(header, fields))
                frequency = Decimal(row[FREQUENCY].strip())
                if not frequency.is_finite() or frequency <= 0 or (samples and frequency <= next(reversed(samples))):
                    raise ValueError("частоты должны быть положительными и строго возрастать")
                values = []
                for magnitude, phase in pairs:
                    db, angle = float(row[magnitude]), float(row[phase])
                    linear = 10.0 ** (db / 20)
                    if not isfinite(linear) or not isfinite(angle):
                        raise ValueError("недопустимый модуль или фаза")
                    values.append((linear, angle))
                samples[frequency] = values
            except (ValueError, OverflowError, InvalidOperation) as exc:
                raise ValueError(f"{path}:{line} — {exc}") from exc
    if not samples:
        raise ValueError(f"{path} — отсутствуют частотные точки")
    return samples


def touchstone(paths):
    columns = [scattering_column(path, port) for port, path in zip(PORTS, paths)]
    grid = tuple(columns[0])
    if any(tuple(column) != grid for column in columns[1:]):
        raise ValueError("частотные сетки четырёх возбуждений различаются")
    yield f'# GHz S MA R {study()["reference_ohm"]}'
    for frequency in grid:
        for receiver in range(4):
            fields = (f"{value:.16g}" for column in columns for value in column[frequency][receiver])
            prefix = f"{frequency} " if receiver == 0 else "  "
            yield prefix + " ".join(fields)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("columns", type=Path, nargs=4, metavar="CSV", help="port-S.csv в порядке возбуждения 1–4")
    args = parser.parse_args()
    try:
        lines = list(touchstone(args.columns))
    except (OSError, ValueError, csv.Error) as exc:
        parser.error(str(exc))
    sys.stdout.write("\n".join(lines) + "\n")
