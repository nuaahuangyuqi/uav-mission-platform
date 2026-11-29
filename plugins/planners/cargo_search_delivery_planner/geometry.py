from collections.abc import Callable
from math import atan2, degrees, hypot

import numpy as np
from scipy.optimize import linear_sum_assignment
from shapely.affinity import rotate
from shapely.geometry import GeometryCollection, MultiPolygon, Polygon, box

from ump.algorithms.routing import XY, FlightSpace
from ump.core.models import DroneState


def _largest_polygon(geom: Polygon | MultiPolygon | GeometryCollection) -> Polygon | None:
    if geom.is_empty:
        return None
    if isinstance(geom, Polygon):
        return geom if geom.area > 1e-4 else None
    polygons = [part for part in geom.geoms if isinstance(part, Polygon) and part.area > 1e-4]
    if not polygons:
        return None
    return max(polygons, key=lambda part: part.area)


def partition_polygon(vertices: list[XY], count: int) -> list[list[XY]]:
    """沿多边形最小外接矩形长轴做等面积条带切分，供多机并行搜索。"""
    if count <= 1:
        return [vertices]
    poly = Polygon(vertices)
    if not poly.is_valid:
        poly = poly.buffer(0)
    if not isinstance(poly, Polygon) or poly.area <= 1e-4:
        return [vertices]

    rect = poly.minimum_rotated_rectangle
    coords = list(rect.exterior.coords)
    # 选择外接矩形较长边作为切分主轴，使各子区形状更紧凑。
    edge_lengths = [
        (hypot(coords[i + 1][0] - coords[i][0], coords[i + 1][1] - coords[i][1]), i)
        for i in range(min(4, len(coords) - 1))
    ]
    _, best_idx = max(edge_lengths)
    dx = coords[best_idx + 1][0] - coords[best_idx][0]
    dy = coords[best_idx + 1][1] - coords[best_idx][1]
    angle_deg = degrees(atan2(dy, dx))
    origin = poly.centroid

    rotated = rotate(poly, -angle_deg, origin=origin)
    minx, miny, maxx, maxy = rotated.bounds
    total_area = rotated.area
    cuts = [minx]
    for index in range(1, count):
        target_area = total_area * index / count
        low, high = cuts[-1], maxx
        for _ in range(28):
            mid = 0.5 * (low + high)
            left_area = rotated.intersection(box(minx, miny - 1.0, mid, maxy + 1.0)).area
            if left_area < target_area:
                low = mid
            else:
                high = mid
        cuts.append(0.5 * (low + high))
    cuts.append(maxx)

    parts: list[list[XY]] = []
    for x0, x1 in zip(cuts, cuts[1:]):
        piece = rotated.intersection(box(x0, miny - 1.0, x1, maxy + 1.0))
        restored = _largest_polygon(rotate(piece, angle_deg, origin=origin))
        if restored is not None:
            ring = [(float(x), float(y)) for x, y in list(restored.exterior.coords)[:-1]]
            if len(ring) >= 3:
                parts.append(ring)
    return parts if len(parts) == count else [vertices]


def assign_polygons(drones: list[DroneState], polygons: list[list[XY]]) -> list[tuple[DroneState, list[XY]]]:
    """基于匈牙利算法按起飞点到子区质心距离做最优指派，避免多机航线交叉。"""
    if len(drones) != len(polygons) or len(drones) <= 1:
        return list(zip(drones, polygons))
    centroids = [Polygon(poly).centroid for poly in polygons]
    cost = np.array([
        [hypot(drone.pose.x - center.x, drone.pose.y - center.y) for center in centroids]
        for drone in drones
    ], dtype=float)
    row_ind, col_ind = linear_sum_assignment(cost)
    return [(drones[int(r)], polygons[int(c)]) for r, c in zip(row_ind, col_ind)]


def drop_hover_altitude(
    target_xy: XY,
    desired_alt: float,
    min_alt: float,
    max_alt: float,
    shapes: list[tuple[list[XY], float | None]],
    space_fn: Callable[[float], FlightSpace],
) -> float:
    """选择既满足安全悬停离地高度（>=1.5m）又避开障碍余量的投放高度。"""
    base = max(desired_alt, min_alt, 1.5)
    candidates = {base, *(height + 0.45 for _, height in shapes if height is not None)}
    for alt in sorted(candidates):
        if base <= alt <= max_alt and space_fn(alt).allows(target_xy, target_xy):
            return alt
    raise ValueError(f"投放点位于禁行区或超出限高：{target_xy}")
