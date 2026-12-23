"""Pure-Python 2D geometry utilities for zone intrusion and trajectory intersection."""

from __future__ import annotations

import math
from collections.abc import Sequence

from app.core.models import BoundingBox, Point2D


def clamp01(value: float) -> float:
    return max(0.0, min(1.0, value))


def distance(p1: tuple[float, float], p2: tuple[float, float]) -> float:
    return math.hypot(p2[0] - p1[0], p2[1] - p1[1])


def bbox_iou(a: BoundingBox, b: BoundingBox) -> float:
    """Compute Intersection over Union between two normalized bounding boxes."""
    inter_x1 = max(a.x1, b.x1)
    inter_y1 = max(a.y1, b.y1)
    inter_x2 = min(a.x2, b.x2)
    inter_y2 = min(a.y2, b.y2)

    if inter_x2 <= inter_x1 or inter_y2 <= inter_y1:
        return 0.0

    inter_area = (inter_x2 - inter_x1) * (inter_y2 - inter_y1)
    area_a = max(0.0, a.x2 - a.x1) * max(0.0, a.y2 - a.y1)
    area_b = max(0.0, b.x2 - b.x1) * max(0.0, b.y2 - b.y1)
    union = area_a + area_b - inter_area
    if union <= 1e-12:
        return 0.0
    return inter_area / union


def point_in_polygon(point: tuple[float, float], polygon: Sequence[Point2D]) -> bool:
    """Ray-casting point-in-polygon check."""
    if len(polygon) < 3:
        return False

    x, y = point
    inside = False
    j = len(polygon) - 1
    for i in range(len(polygon)):
        xi, yi = polygon[i].x, polygon[i].y
        xj, yj = polygon[j].x, polygon[j].y

        intersects = ((yi > y) != (yj > y)) and (
            x < (xj - xi) * (y - yi) / ((yj - yi) if abs(yj - yi) > 1e-12 else 1e-12) + xi
        )
        if intersects:
            inside = not inside
        j = i
    return inside


def _orientation(
    a: tuple[float, float], b: tuple[float, float], c: tuple[float, float]
) -> float:
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _on_segment(
    a: tuple[float, float], b: tuple[float, float], p: tuple[float, float]
) -> bool:
    return (
        min(a[0], b[0]) - 1e-9 <= p[0] <= max(a[0], b[0]) + 1e-9
        and min(a[1], b[1]) - 1e-9 <= p[1] <= max(a[1], b[1]) + 1e-9
    )


def segments_intersect(
    a1: tuple[float, float],
    a2: tuple[float, float],
    b1: tuple[float, float],
    b2: tuple[float, float],
) -> bool:
    """Return True if line segment a1->a2 intersects line segment b1->b2."""
    o1 = _orientation(a1, a2, b1)
    o2 = _orientation(a1, a2, b2)
    o3 = _orientation(b1, b2, a1)
    o4 = _orientation(b1, b2, a2)

    if (o1 > 0 and o2 < 0 or o1 < 0 and o2 > 0) and (
        o3 > 0 and o4 < 0 or o3 < 0 and o4 > 0
    ):
        return True

    if abs(o1) <= 1e-9 and _on_segment(a1, a2, b1):
        return True
    if abs(o2) <= 1e-9 and _on_segment(a1, a2, b2):
        return True
    if abs(o3) <= 1e-9 and _on_segment(b1, b2, a1):
        return True
    if abs(o4) <= 1e-9 and _on_segment(b1, b2, a2):
        return True
    return False


def segment_intersects_polygon(
    start: tuple[float, float], end: tuple[float, float], polygon: Sequence[Point2D]
) -> bool:
    """Return True if a trajectory segment enters or crosses a polygon."""
    if len(polygon) < 3:
        return False
    if point_in_polygon(start, polygon) or point_in_polygon(end, polygon):
        return True
    for i in range(len(polygon)):
        p1 = (polygon[i].x, polygon[i].y)
        p2 = (polygon[(i + 1) % len(polygon)].x, polygon[(i + 1) % len(polygon)].y)
        if segments_intersect(start, end, p1, p2):
            return True
    return False


def angular_diff_deg(a: float, b: float) -> float:
    """Smallest absolute angular difference between two headings in degrees."""
    diff = (a - b + 180.0) % 360.0 - 180.0
    return abs(diff)
