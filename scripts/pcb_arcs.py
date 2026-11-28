"""Номинальная геометрия дуг KiCad, заданных тремя точками."""

from fractions import Fraction
from math import atan2, ceil, cos, hypot, sin, sqrt, tau
from typing import NamedTuple

if __package__:
    from .pcb_segments import orientation
else:
    from pcb_segments import orientation


class Arc(NamedTuple):
    start: tuple
    end: tuple
    center: tuple
    side: int
    radius_squared: Fraction


def sign(value):
    return (value > 0) - (value < 0)


def arc_from_points(start, mid, end):
    ux, uy = mid[0] - start[0], mid[1] - start[1]
    vx, vy = end[0] - start[0], end[1] - start[1]
    cross = ux * vy - uy * vx
    if not cross:
        return None
    u_squared, v_squared = ux * ux + uy * uy, vx * vx + vy * vy
    dx = Fraction(u_squared * vy - v_squared * uy, 2 * cross)
    dy = Fraction(ux * v_squared - vx * u_squared, 2 * cross)
    return Arc(start, end, (start[0] + dx, start[1] + dy), -sign(cross), dx * dx + dy * dy)


def arc_chords(arc, units_per_mm):
    # Bound sagitta by r * angle² / 8 and allow two native units for point rounding.
    radius = sqrt(arc.radius_squared)
    cx, cy = arc.center
    if max(abs(cx), abs(cy), radius) > 2 ** 31:
        return None
    start = atan2(arc.start[1] - cy, arc.start[0] - cx)
    end = atan2(arc.end[1] - cy, arc.end[0] - cx)
    direction = -arc.side
    sweep = direction * ((direction * (end - start)) % tau)
    if not sweep:
        return None
    target = max(1, units_per_mm // 1000)
    count = max(1, ceil(abs(sweep) * sqrt(radius / (8 * target))))
    points = [arc.start]
    for index in range(1, count):
        angle = start + sweep * index / count
        points.append((round(cx + radius * cos(angle)), round(cy + radius * sin(angle))))
    points.append(arc.end)
    error = ceil(radius * (sweep / count) ** 2 / 8) + 2
    return tuple(zip(points, points[1:])), error


def radical_sign(value, coefficient, squared):
    # Compare opposite-signed terms by squaring, without rounding a root or an endpoint.
    if not squared or not coefficient:
        return sign(value)
    if not value or sign(value) == sign(coefficient):
        return sign(coefficient)
    return sign(value) * sign(value * value - coefficient * coefficient * squared)


def parameter_sign(constant, factor, root):
    offset, squared, direction = root
    return radical_sign(constant + factor * offset, factor * direction, squared)


def line_circle_roots(origin, direction, center, radius_squared):
    x, y = origin[0] - center[0], origin[1] - center[1]
    dx, dy = direction
    length_squared = dx * dx + dy * dy
    offset = Fraction(-(x * dx + y * dy), length_squared)
    delta = Fraction(radius_squared - (x + dx * offset) ** 2 - (y + dy * offset) ** 2, length_squared)
    if delta < 0:
        return ()
    if delta == 0:
        return ((offset, delta, 0),)
    return ((offset, delta, -1), (offset, delta, 1))


def arc_contains_root(arc, origin, direction, root):
    # The chord through the endpoints separates the two possible arcs.
    base = orientation(arc.start, arc.end, origin)
    slope = orientation(arc.start, arc.end, (origin[0] + direction[0], origin[1] + direction[1])) - base
    return arc.side * parameter_sign(base, slope, root) >= 0


def root_at_point(point, origin, direction, root):
    return all(parameter_sign(origin[i] - point[i], direction[i], root) == 0 for i in (0, 1))


def arc_crosses_segment(arc, segment):
    start, end = segment
    direction = end[0] - start[0], end[1] - start[1]
    shared = {arc.start, arc.end}.intersection(segment)
    for root in line_circle_roots(start, direction, arc.center, arc.radius_squared):
        if parameter_sign(0, 1, root) < 0 or parameter_sign(-1, 1, root) > 0:
            continue
        if arc_contains_root(arc, start, direction, root) and not any(
            root_at_point(point, start, direction, root) for point in shared
        ):
            return True
    return False


def circle_intersection_line(first, center, radius_squared):
    dx, dy = center[0] - first.center[0], center[1] - first.center[1]
    separation = dx * dx + dy * dy
    along = Fraction(first.radius_squared - radius_squared + separation, 2 * separation)
    origin = first.center[0] + dx * along, first.center[1] + dy * along
    direction = -dy, dx
    return origin, direction, line_circle_roots(origin, direction, first.center, first.radius_squared)


def arc_crosses_circle(arc, center, radius):
    if arc.center == center:
        return arc.radius_squared == radius ** 2
    origin, direction, roots = circle_intersection_line(arc, center, radius ** 2)
    return any(arc_contains_root(arc, origin, direction, root) for root in roots)


def arcs_cross(first, second):
    shared = {first.start, first.end}.intersection((second.start, second.end))
    if first.center == second.center:
        if first.radius_squared != second.radius_squared:
            return False
        if len(shared) == 2:
            return first.side == (second.side if first.start == second.start else -second.side)
        return any(
            arc.side * orientation(arc.start, arc.end, point) > 0
            for arc, endpoints in ((first, (second.start, second.end)), (second, (first.start, first.end)))
            for point in endpoints
        )
    origin, direction, roots = circle_intersection_line(first, second.center, second.radius_squared)
    return any(
        arc_contains_root(first, origin, direction, root)
        and arc_contains_root(second, origin, direction, root)
        and not any(root_at_point(point, origin, direction, root) for point in shared)
        for root in roots
    )
