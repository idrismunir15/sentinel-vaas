"""Unit tests for 2D computational geometry utilities."""

from app.analytics.geometry import (
    angular_diff_deg,
    bbox_iou,
    point_in_polygon,
    segment_intersects_polygon,
    segments_intersect,
)
from app.core.models import BoundingBox, Point2D


def test_point_in_polygon() -> None:
    square = [
        Point2D(x=0.2, y=0.2),
        Point2D(x=0.6, y=0.2),
        Point2D(x=0.6, y=0.6),
        Point2D(x=0.2, y=0.6),
    ]
    assert point_in_polygon((0.4, 0.4), square) is True
    assert point_in_polygon((0.1, 0.4), square) is False
    assert point_in_polygon((0.8, 0.8), square) is False


def test_segments_intersect() -> None:
    assert segments_intersect((0.0, 0.5), (1.0, 0.5), (0.5, 0.0), (0.5, 1.0)) is True
    assert segments_intersect((0.0, 0.1), (1.0, 0.1), (0.0, 0.8), (1.0, 0.8)) is False


def test_segment_intersects_polygon() -> None:
    zone = [
        Point2D(x=0.6, y=0.2),
        Point2D(x=0.9, y=0.2),
        Point2D(x=0.9, y=0.7),
        Point2D(x=0.6, y=0.7),
    ]
    assert segment_intersects_polygon((0.3, 0.4), (0.7, 0.4), zone) is True
    assert segment_intersects_polygon((0.1, 0.1), (0.4, 0.15), zone) is False


def test_bbox_iou() -> None:
    a = BoundingBox(x1=0.2, y1=0.2, x2=0.4, y2=0.4)
    b = BoundingBox(x1=0.3, y1=0.2, x2=0.5, y2=0.4)
    c = BoundingBox(x1=0.6, y1=0.6, x2=0.8, y2=0.8)
    assert round(bbox_iou(a, b), 4) == round(1 / 3, 4)
    assert bbox_iou(a, c) == 0.0


def test_angular_diff_deg() -> None:
    assert angular_diff_deg(10.0, 350.0) == 20.0
    assert angular_diff_deg(90.0, 180.0) == 90.0
