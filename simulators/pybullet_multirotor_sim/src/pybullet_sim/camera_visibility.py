from itertools import pairwise
from math import pi

import numpy as np
from numpy.typing import NDArray
from shapely import area, convex_hull, get_parts, intersection, intersects, linestrings, multipoints, union_all
from shapely.geometry import LineString, Point, Polygon

from .scene import XY

OBSTACLE_TOLERANCE_M = 1e-3
FOOTPRINT_RAYS = 33
Occluder = tuple[Polygon, float]


def visible_points(
    eye: NDArray[np.float64], points: NDArray[np.float64], obstacles: tuple[Occluder, ...],
) -> NDArray[np.bool_]:
    visible = np.ones(len(points), dtype=bool)
    for polygon, roof in obstacles:
        indices = np.flatnonzero(visible & ((eye[2] <= roof) | (points[:, 2] <= roof)))
        if not indices.size:
            continue
        ends = points[indices, :2].copy()
        starts = np.broadcast_to(eye[:2], ends.shape)
        heights = points[indices, 2]
        # 裁出相机到目标的线段中低于墙顶的部分，再检查其水平投影。
        if eye[2] > roof:
            fraction = (eye[2] - roof) / (eye[2] - heights)
            starts = starts + fraction[:, None] * (ends - starts)
        else:
            above = heights > roof
            fraction = (roof - eye[2]) / (heights[above] - eye[2])
            ends[above] = starts[above] + fraction[:, None] * (ends[above] - starts[above])
        visible[indices] = ~intersects(polygon, linestrings(np.stack((starts, ends), axis=1)))
    return visible


def clip_footprint(
    view: Polygon, eye: NDArray[np.float64], heading: NDArray[np.float64], right: NDArray[np.float64],
    obstacles: tuple[Occluder, ...], radius: float,
) -> list[XY]:
    if view.is_empty:
        return []
    origin = Point(eye[:2])
    visible = view
    for polygon, roof in obstacles:
        distance = polygon.distance(origin)
        if distance > radius:
            continue
        if roof >= eye[2] and distance == 0:
            return []
        scale = eye[2] / (eye[2] - roof) if roof < eye[2] else radius / distance + 1
        if distance > 0:
            scale = min(scale, radius / distance + 1)
        # 地面阴影是障碍物从底面到屋顶沿相机光心投影形成的区域。
        # 逐边扫掠缩放可保留凹多边形，用精确阴影阻止相邻采样射线之间穿墙。
        base = np.asarray(polygon.exterior.coords)
        top = eye[:2] + scale * (base - eye[:2])
        faces = [Polygon((a, b, d, c)) for (a, b), (c, d) in zip(pairwise(base), pairwise(top))]
        visible = visible.difference(union_all([polygon, *(face for face in faces if face.area > 0)]))
        if visible.is_empty:
            return []
    if visible.equals(view):
        return list(view.exterior.coords)[:-1]

    offsets = np.asarray(view.exterior.coords)[:-1] - eye[:2]
    full_circle = view.covers(origin)
    if full_circle:
        angles = np.linspace(-pi, pi, FOOTPRINT_RAYS)
    else:
        bearings = np.arctan2(offsets @ right, offsets @ heading)
        angles = np.linspace(bearings.min(), bearings.max(), FOOTPRINT_RAYS)
        angles = np.unique(np.r_[angles, bearings])
    directions = np.cos(angles)[:, None] * heading + np.sin(angles)[:, None] * right
    if full_circle:
        directions[-1] = directions[0]
    rays = linestrings(np.stack((np.broadcast_to(eye[:2], directions.shape), eye[:2] + radius * directions), axis=1))
    spans = []
    for hit in intersection(visible, rays):
        segments = [part for part in get_parts(hit)
                    if isinstance(part, LineString) and not part.is_empty]
        if not segments:
            spans.append(None)
            continue
        first = min(segments, key=origin.distance)
        start, end = first.coords[0], first.coords[-1]
        spans.append((start, end) if origin.distance(Point(start)) <= origin.distance(Point(end)) else (end, start))

    # 有遮挡的角度可能没有可见段，只拼相邻角度，再扣一次阴影防止边缘连线跨过窄墙。
    corners = [(*left, *reversed(right_span)) for left, right_span in pairwise(spans)
               if left is not None and right_span is not None]
    if not corners:
        return []
    # 相邻射线之间的条带本应是凸的。两端几乎重合时，用凸包消除浮点误差造成的自交。
    strips = convex_hull(multipoints(corners))
    outline = union_all(strips[area(strips) > 0]).intersection(visible)
    # Wire 只传一个无洞外环，保留最大的可见连通片。
    parts = [part for part in get_parts(outline) if isinstance(part, Polygon) and not part.interiors]
    return list(max(parts, key=lambda part: part.area).exterior.coords)[:-1] if parts else []
