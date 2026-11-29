"""障碍净空加权均衡分区与多机匈牙利最优指派。"""

from collections.abc import Callable
from math import hypot

import numpy as np
from scipy.optimize import linear_sum_assignment
from shapely.geometry import GeometryCollection, MultiPolygon, Polygon, box
from shapely.geometry.base import BaseGeometry
from shapely.ops import unary_union

from ump.algorithms.routing import XY, FlightSpace
from ump.core.models import DroneState


def _largest_polygon(geom: BaseGeometry) -> Polygon | None:
    if geom.is_empty:
        return None
    if isinstance(geom, Polygon):
        return geom if geom.area > 1e-4 else None
    if isinstance(geom, (MultiPolygon, GeometryCollection)):
        parts = [item for item in geom.geoms if isinstance(item, Polygon) and item.area > 1e-4]
        return max(parts, key=lambda item: item.area) if parts else None
    return None


def _ring(poly: Polygon) -> list[XY]:
    return [(float(x), float(y)) for x, y in list(poly.exterior.coords)[:-1]]


def partition_net_areas(
    vertices: list[XY],
    count: int,
    obstacles: list[tuple[list[XY], float | None]],
    altitude: float,
) -> list[list[XY]]:
    """按扣除高障碍物后的可搜索净空面积做递归二分，生成紧凑且工作量均衡的子区。"""
    if count <= 1:
        return [vertices]
    poly = Polygon(vertices)
    if not poly.is_valid:
        poly = poly.buffer(0)
    if not isinstance(poly, Polygon) or poly.area <= 1e-4:
        return [vertices]

    # 仅扣除高于或阻挡视线的障碍物占地，按真实可搜索净空面积均衡切分。
    blocking = [Polygon(shape) for shape, height in obstacles if height is None or height > 0.2]
    occupied = unary_union(blocking) if blocking else Polygon()

    def split_recursive(region: Polygon, n: int) -> list[Polygon]:
        if n <= 1:
            return [region]
        net = region.difference(occupied) if not occupied.is_empty else region
        weight_geom = net if net.area > 1e-3 else region
        minx, miny, maxx, maxy = region.bounds
        left_n = n // 2
        right_n = n - left_n
        target = weight_geom.area * (left_n / n)

        horizontal_split = (maxx - minx) >= (maxy - miny)
        low, high = (minx, maxx) if horizontal_split else (miny, maxy)
        for _ in range(22):
            mid = 0.5 * (low + high)
            clip = (
                box(minx - 1.0, miny - 1.0, mid, maxy + 1.0)
                if horizontal_split
                else box(minx - 1.0, miny - 1.0, maxx + 1.0, mid)
            )
            if weight_geom.intersection(clip).area < target:
                low = mid
            else:
                high = mid
        cut = 0.5 * (low + high)
        if horizontal_split:
            left_box = box(minx - 1.0, miny - 1.0, cut, maxy + 1.0)
            right_box = box(cut, miny - 1.0, maxx + 1.0, maxy + 1.0)
        else:
            left_box = box(minx - 1.0, miny - 1.0, maxx + 1.0, cut)
            right_box = box(minx - 1.0, cut, maxx + 1.0, maxy + 1.0)

        left_poly = _largest_polygon(region.intersection(left_box))
        right_poly = _largest_polygon(region.intersection(right_box))
        if left_poly is None or right_poly is None:
            return [region]
        return [*split_recursive(left_poly, left_n), *split_recursive(right_poly, right_n)]

    parts = split_recursive(poly, count)
    rings = [_ring(part) for part in parts if len(_ring(part)) >= 3]
    return rings if len(rings) == count else [vertices]


def assign_scouts_to_polygons(
    drones: list[DroneState], polygons: list[list[XY]],
) -> list[tuple[DroneState, list[XY]]]:
    """用匈牙利算法按起飞/当前位置到子区质心距离做最优指派，避免多机初始交叉。"""
    if len(drones) != len(polygons) or len(drones) <= 1:
        return list(zip(drones, polygons))
    centroids = [Polygon(poly).centroid for poly in polygons]
    cost = np.array(
        [
            [hypot(drone.pose.x - center.x, drone.pose.y - center.y) for center in centroids]
            for drone in drones
        ],
        dtype=float,
    )
    row_ind, col_ind = linear_sum_assignment(cost)
    return [(drones[int(r)], polygons[int(c)]) for r, c in zip(row_ind, col_ind)]


def safe_hover_altitude(
    target_xy: XY,
    desired_alt: float,
    min_alt: float,
    max_alt: float,
    shapes: list[tuple[list[XY], float | None]],
    space_fn: Callable[[float], FlightSpace],
) -> float:
    """选择既满足安全离地高度（>=1.5m）又避开障碍余量的悬停/查证/投放高度。"""
    base = max(desired_alt, min_alt, 1.5)
    candidates = {base, *(height + 0.5 for _, height in shapes if height is not None)}
    for alt in sorted(candidates):
        if base <= alt <= max_alt and space_fn(alt).allows(target_xy, target_xy):
            return alt
    raise ValueError(f"目标点位于禁行区或超出限高：{target_xy}")
