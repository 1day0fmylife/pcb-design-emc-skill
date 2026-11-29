"""Сформировать конфигурацию Palace для одной колонки матрицы via fence A/B."""

import argparse
import json
from pathlib import Path

from via_fence_ab import study


def physical_groups(mesh):
    """Прочитать именованные атрибуты из текстовой сетки Gmsh MSH 2.2."""
    with mesh.open(encoding="ascii") as source:
        if source.readline().strip() != "$MeshFormat" or source.readline().split() != ["2.2", "0", "8"]:
            raise ValueError("ожидается текстовая сетка Gmsh MSH 2.2")
        for line in source:
            if line.strip() == "$PhysicalNames":
                break
        else:
            raise ValueError("отсутствует секция $PhysicalNames")

        count = int(source.readline())
        groups = {}
        tags = set()
        for _ in range(count):
            dimension, tag, quoted_name = source.readline().split(maxsplit=2)
            dimension, tag = int(dimension), int(tag)
            name = json.loads(quoted_name)
            if not isinstance(name, str) or dimension not in (2, 3) or tag <= 0:
                raise ValueError("некорректная физическая группа")
            if (dimension, name) in groups or (dimension, tag) in tags:
                raise ValueError(f"повторная физическая группа: {name}")
            groups[dimension, name] = tag
            tags.add((dimension, tag))
        if source.readline().strip() != "$EndPhysicalNames":
            raise ValueError("некорректное окончание секции $PhysicalNames")
        return groups


def palace_config(mesh, output, excitation):
    model = study()
    ports = [port["number"] for port in model["ports"]]
    metal = [sheet["id"] for sheet in model["upper_strips"]] + [model["port_reference"], "via_barrels"]
    exterior = ["outer_air", "outer_substrate", "via_openings", "port_near", "port_far"]
    names = {(2, name) for name in (*metal, *exterior, *(f"port_{port}" for port in ports))}
    names.update({(3, "substrate"), (3, "air")})
    groups = physical_groups(mesh)
    if groups.keys() != names:
        missing = ", ".join(name for _, name in sorted(names - groups.keys())) or "—"
        extra = ", ".join(name for _, name in sorted(groups.keys() - names)) or "—"
        raise ValueError(f"несовместимые физические группы. Отсутствуют: {missing}. Лишние: {extra}")

    frequencies = model["frequency_hz"]
    dielectric = model["dielectric"]
    return {
        "Problem": {"Type": "Driven", "Output": str(output.resolve())},
        "Model": {"Mesh": str(mesh.resolve()), "L0": 0.001},
        "Domains": {"Materials": [
            {"Attributes": [groups[3, "substrate"]], "Permittivity": dielectric["relative_permittivity"],
             "LossTan": dielectric["loss_tangent"]},
            {"Attributes": [groups[3, "air"]], "Permittivity": 1.0},
        ]},
        "Boundaries": {
            "PEC": {"Attributes": [groups[2, name] for name in metal]},
            "Absorbing": {"Attributes": [groups[2, name] for name in exterior], "Order": 1},
            "LumpedPort": [
                {"Index": port, "Attributes": [groups[2, f"port_{port}"]], "Direction": "-Z",
                 "R": model["reference_ohm"], "Excitation": port == excitation}
                for port in ports
            ],
        },
        "Solver": {"Driven": {
            "MinFreq": frequencies[0] / 1e9, "MaxFreq": frequencies[-1] / 1e9,
            "FreqStep": (frequencies[1] - frequencies[0]) / 1e9,
        }},
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mesh", type=Path, help="текстовая сетка Gmsh с --lumped-ports")
    parser.add_argument("--excite", type=int, choices=range(1, 5), required=True)
    parser.add_argument("--output-dir", type=Path, required=True, help="каталог результатов Palace")
    args = parser.parse_args()
    try:
        config = palace_config(args.mesh, args.output_dir, args.excite)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(json.dumps(config, indent=2, allow_nan=False))
