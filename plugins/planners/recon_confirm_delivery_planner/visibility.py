"""3D 视线遮挡仿真、未覆盖盲区聚类与调姿补看视点（Next-Best-View）求解。"""

from collections import deque
from dataclasses import dataclass
from itertools import pairwise
from math import atan2, ceil, cos, floor, hypot, pi, radians, sin, tan
from typing import NamedTuple

import numpy as np
from shapely.geometry import JOIN_STYLE, LineString, Point, Polygon
from shapely.geometry.base import BaseGeometry
from shapely.ops import unary_union

from ump.algorithms.fov_search import CameraScanConfig, Waypoint, fov_geometry
from ump.algorithms.routing import XY, FlightSpace

OBSTACLE_EPS = 1e-3
DEFAULT_MAX_RANGE_M = 18.0
DEFAULT_GRID_STEP_M = 1.5


class RelookViewpoint(NamedTuple):
    x: float
    y: float
    z: float
    yaw: float
    covered_cells: int


@dataclass(frozen=True)
class _ObstaclePrism:
    polygon: Polygon
    blocker: Polygon
    bounds: tuple[float, float, float, float]
    height: float | None


def _build_prisms(obstacles: list[tuple[list[XY], float | None]]) -> list[_ObstaclePrism]:
    prisms: list[_ObstaclePrism] = []
    for verts, height in obstacles:
        poly = Polygon(verts)
        if not poly.is_valid:
            poly = poly.buffer(0)
        if not isinstance(poly, Polygon) or poly.area <= 1e-6:
            continue
        blocker = poly.buffer(OBSTACLE_EPS, join_style=JOIN_STYLE.mitre)
        prisms.append(_ObstaclePrism(poly, blocker, blocker.bounds, height))
    return prisms


def _normalize_yaw(angle: float) -> float:
    while angle > pi:
        angle -= 2 * pi
    while angle < -pi:
        angle += 2 * pi
    return angle


def _net_grid_cells(
    area: BaseGeometry,
    prisms: list[_ObstaclePrism],
    step: float,
) -> np.ndarray:
    """在搜索区域内生成排除障碍物占地后的地面净空网格中心数组 (M, 2)。"""
    if prisms:
        occupied = unary_union([prism.polygon for prism in prisms])
        net = area.difference(occupied)
    else:
        net = area
    if net.is_empty:
        return np.empty((0, 2), dtype=float)

    minx, miny, maxx, maxy = net.bounds
    x0 = floor(minx / step) * step + 0.5 * step
    y0 = floor(miny / step) * step + 0.5 * step
    xs = np.arange(x0, maxx + 1e-6, step)
    ys = np.arange(y0, maxy + 1e-6, step)
    points: list[tuple[float, float]] = []
    for x in xs:
        for y in ys:
            if net.contains(Point(float(x), float(y))):
                points.append((float(x), float(y)))
    return np.asarray(points, dtype=float) if points else np.empty((0, 2), dtype=float)


def visible_indices_from_pose(
    cells: np.ndarray,
    pose_xyz: tuple[float, float, float],
    yaw: float,
    camera: CameraScanConfig,
    prisms: list[_ObstaclePrism],
    *,
    max_range: float = DEFAULT_MAX_RANGE_M,
    frustum_margin: float = 0.92,
) -> np.ndarray:
    """计算前倾相机在给定 3D 位姿下能够无障碍遮挡观测到的地面网格索引。"""
    if cells.size == 0:
        return np.empty(0, dtype=int)
    ex, ey, ez = pose_xyz
    if ez <= 0.1:
        return np.empty(0, dtype=int)

    pitch = radians(camera.camera_pitch_deg)
    forward = np.array((cos(pitch) * cos(yaw), cos(pitch) * sin(yaw), -sin(pitch)), dtype=float)
    right = np.array((sin(yaw), -cos(yaw), 0.0), dtype=float)
    up = np.cross(right, forward)

    dx = cells[:, 0] - ex
    dy = cells[:, 1] - ey
    dz = -ez

    depth = dx * forward[0] + dy * forward[1] + dz * forward[2]
    in_depth = (depth >= 0.4) & (depth <= max_range)
    if not np.any(in_depth):
        return np.empty(0, dtype=int)

    cand_idx = np.flatnonzero(in_depth)
    d_sel = depth[cand_idx]
    u = (dx[cand_idx] * right[0] + dy[cand_idx] * right[1]) / d_sel
    v = (dx[cand_idx] * up[0] + dy[cand_idx] * up[1] + dz * up[2]) / d_sel

    max_u = tan(radians(camera.camera_hfov_deg / 2)) * frustum_margin
    max_v = tan(radians(camera.camera_vfov_deg / 2)) * frustum_margin
    in_fov = (np.abs(u) <= max_u) & (np.abs(v) <= max_v)
    cand_idx = cand_idx[in_fov]
    if cand_idx.size == 0 or not prisms:
        return cand_idx

    # 3D 视线遮挡检验：仅检查射线高度降到障碍物顶部以下后的水平投影段是否穿墙。
    visible: list[int] = []
    for idx in cand_idx:
        gx, gy = float(cells[idx, 0]), float(cells[idx, 1])
        seg_minx, seg_maxx = (ex, gx) if ex <= gx else (gx, ex)
        seg_miny, seg_maxy = (ey, gy) if ey <= gy else (gy, ey)
        blocked = False
        for prism in prisms:
            pminx, pminy, pmaxx, pmaxy = prism.bounds
            if seg_maxx < pminx or seg_minx > pmaxx or seg_maxy < pminy or seg_miny > pmaxy:
                continue
            start_t = max(0.0, 1.0 - (prism.height + OBSTACLE_EPS) / ez) if prism.height is not None else 0.0
            sx = ex + start_t * (gx - ex)
            sy = ey + start_t * (gy - ey)
            if prism.blocker.intersects(LineString(((sx, sy), (gx, gy)))):
                blocked = True
                break
        if not blocked:
            visible.append(int(idx))
    return np.asarray(visible, dtype=int)


def find_static_occluded_cells(
    polygon_vertices: list[XY],
    route: list[Waypoint],
    altitude: float,
    camera: CameraScanConfig,
    obstacles: list[tuple[list[XY], float | None]],
    *,
    grid_step_m: float = DEFAULT_GRID_STEP_M,
    sample_spacing_m: float = 2.0,
) -> np.ndarray:
    """在预规划阶段模拟扫描航线的 3D 遮挡视野，找出被障碍物挡住的阴影盲区网格。"""
    if not route:
        return np.empty((0, 2), dtype=float)
    return find_joint_static_occluded_cells(
        [polygon_vertices], [route], altitude, camera, obstacles,
        grid_step_m=grid_step_m, sample_spacing_m=sample_spacing_m,
    )


def find_joint_static_occluded_cells(
    area_polygons: list[list[XY]],
    routes: list[list[Waypoint]],
    altitude: float,
    camera: CameraScanConfig,
    obstacles: list[tuple[list[XY], float | None]],
    *,
    grid_step_m: float = DEFAULT_GRID_STEP_M,
    sample_spacing_m: float = 2.0,
    route_altitudes: list[list[float]] | None = None,
) -> np.ndarray:
    """合并搜索区并累计所有航线的视野，航点可使用各自的转场或扫描高度。"""
    prisms = _build_prisms(obstacles)
    polygons = [Polygon(vertices) for vertices in area_polygons]
    area = unary_union([poly if poly.is_valid else poly.buffer(0) for poly in polygons])
    cells = _net_grid_cells(area, prisms, grid_step_m)

    seen = np.zeros(len(cells), dtype=bool)
    def mark_seen(x: float, y: float, z: float, yaw: float) -> None:
        unseen_idx = np.flatnonzero(~seen)
        hit = visible_indices_from_pose(cells[unseen_idx], (x, y, z), yaw, camera, prisms)
        seen[unseen_idx[hit]] = True

    for index, route in enumerate(routes):
        if not route:
            continue
        heights = route_altitudes[index] if route_altitudes is not None else [altitude] * len(route)
        mark_seen(*route[0].xy, heights[0], route[0].yaw)
        # 水平转场和垂直升降均按实际 3D 航点采样，并共享同一份已见网格。
        for (prev, prev_z), (curr, curr_z) in pairwise(zip(route, heights, strict=True)):
            dx, dy, dz = curr.xy[0] - prev.xy[0], curr.xy[1] - prev.xy[1], curr_z - prev_z
            steps = max(1, ceil(hypot(dx, dy, dz) / sample_spacing_m))
            yaw = atan2(dy, dx) if hypot(dx, dy) > 1e-6 else curr.yaw
            for step in range(1, steps):
                fraction = step / steps
                mark_seen(prev.xy[0] + dx * fraction, prev.xy[1] + dy * fraction, prev_z + dz * fraction, yaw)
            mark_seen(*curr.xy, curr_z, curr.yaw)
            if seen.all():
                return cells[~seen]
    return cells[~seen]


def find_runtime_uncovered_cells(
    polygon_vertices: list[XY],
    covered_cells: list[list[float]] | list[tuple[float, float]],
    coverage_cell_size_m: float,
    obstacles: list[tuple[list[XY], float | None]],
    *,
    grid_step_m: float = DEFAULT_GRID_STEP_M,
) -> np.ndarray:
    """结合运行期真实已覆盖网格 covered_cells，计算搜索区内仍未被探测到的净空盲区。"""
    prisms = _build_prisms(obstacles)
    area = Polygon(polygon_vertices)
    cells = _net_grid_cells(area if area.is_valid else area.buffer(0), prisms, grid_step_m)
    if cells.size == 0:
        return np.empty((0, 2), dtype=float)
    if not covered_cells or coverage_cell_size_m <= 0:
        return cells

    covered_arr = np.asarray(covered_cells, dtype=float)
    if covered_arr.ndim != 2 or covered_arr.shape[1] < 2:
        return cells
    covered_xy = covered_arr[:, :2]
    # 若某个规划网格中心半径 0.75 * grid_step_m 内存在真实已覆盖细网格，即认为该规划格已观测到。
    radius_sq = (max(0.75 * grid_step_m, coverage_cell_size_m)) ** 2
    uncovered: list[int] = []
    for idx in range(len(cells)):
        diff = covered_xy - cells[idx]
        if not np.any(diff[:, 0] ** 2 + diff[:, 1] ** 2 <= radius_sq):
            uncovered.append(idx)
    return cells[uncovered] if uncovered else np.empty((0, 2), dtype=float)


def _cluster_cells(cells: np.ndarray, step: float, min_cluster_cells: int) -> list[np.ndarray]:
    """将未覆盖盲区网格按 8 邻域连通聚类，过滤单格零星噪点。"""
    if cells.size == 0:
        return []
    # 网格中心位于 (k + 0.5) * step，必须使用 floor 而非 round（避免银行家舍入跳格冲突）。
    key_to_idx: dict[tuple[int, int], int] = {
        (floor(float(x) / step + 1e-6), floor(float(y) / step + 1e-6)): idx
        for idx, (x, y) in enumerate(cells)
    }
    visited: set[tuple[int, int]] = set()
    clusters: list[np.ndarray] = []
    neighbors = ((-1, -1), (-1, 0), (-1, 1), (0, -1), (0, 1), (1, -1), (1, 0), (1, 1))
    for key in key_to_idx:
        if key in visited:
            continue
        queue = deque([key])
        visited.add(key)
        indices: list[int] = []
        while queue:
            cx, cy = queue.popleft()
            indices.append(key_to_idx[(cx, cy)])
            for dx, dy in neighbors:
                nxt = (cx + dx, cy + dy)
                if nxt in key_to_idx and nxt not in visited:
                    visited.add(nxt)
                    queue.append(nxt)
        if len(indices) >= min_cluster_cells:
            clusters.append(cells[indices])
    clusters.sort(key=len, reverse=True)
    return clusters


def plan_relook_viewpoints(
    uncovered_cells: np.ndarray,
    altitude: float,
    camera: CameraScanConfig,
    obstacles: list[tuple[list[XY], float | None]],
    space: FlightSpace,
    *,
    start_xy: XY | None = None,
    grid_step_m: float = DEFAULT_GRID_STEP_M,
    min_cluster_cells: int = 2,
    max_viewpoints: int = 5,
    max_alt: float | None = None,
    space_at_alt: object | None = None,
) -> list[RelookViewpoint]:
    """针对障碍物遮挡盲区，枚举无遮挡观测方位与机头偏航，求解 Next-Best-View 调姿补看序列。"""
    if uncovered_cells.size == 0 or max_viewpoints <= 0:
        return []
    prisms = _build_prisms(obstacles)
    clusters = _cluster_cells(uncovered_cells, grid_step_m, min_cluster_cells)
    if not clusters:
        return []

    geom = fov_geometry(
        altitude, camera.camera_hfov_deg, camera.camera_vfov_deg, camera.camera_pitch_deg, camera.overlap_ratio,
    )
    # 候选视点绕盲区 12 个方位、近/中/远三档距离展开，确保既有近距清晰观测又能退至院墙外向内窥视。
    bearings = [i * (2 * pi / 12) for i in range(12)]
    radii = sorted({
        max(1.2, 0.5 * (geom.d_near + geom.d_center)),
        max(1.8, geom.d_center),
        max(2.5, min(DEFAULT_MAX_RANGE_M * 0.7, 0.72 * geom.d_far)),
    })

    remaining = np.vstack(clusters)
    selected: list[RelookViewpoint] = []

    for _ in range(max_viewpoints):
        if remaining.size == 0:
            break
        # 每次针对当前剩余未覆盖网格重新聚类，选取最大盲区簇内最接近质心的真实地面点作为锚点。
        live_clusters = _cluster_cells(remaining, grid_step_m, min_cluster_cells)
        if not live_clusters:
            break
        cluster = live_clusters[0]
        mean_xy = cluster.mean(axis=0)
        anchor_idx = int(np.argmin(np.sum((cluster - mean_xy) ** 2, axis=1)))
        center_x, center_y = float(cluster[anchor_idx, 0]), float(cluster[anchor_idx, 1])
        best_pose: RelookViewpoint | None = None
        best_hit: np.ndarray = np.empty(0, dtype=int)

        candidate_alts = [altitude]
        if max_alt is not None and space_at_alt is not None and altitude + 2.0 <= max_alt:
            candidate_alts.append(altitude + 2.0)

        for cand_alt in candidate_alts:
            cand_space = space if cand_alt == altitude else space_at_alt(cand_alt)  # type: ignore[operator]
            for dist in radii:
                for angle in bearings:
                    vx = center_x + dist * cos(angle)
                    vy = center_y + dist * sin(angle)
                    if not cand_space.allows((vx, vy), (vx, vy)):
                        continue
                    yaw = _normalize_yaw(atan2(center_y - vy, center_x - vx))
                    hit = visible_indices_from_pose(remaining, (vx, vy, cand_alt), yaw, camera, prisms)
                    if hit.size > best_hit.size:
                        best_hit = hit
                        best_pose = RelookViewpoint(vx, vy, cand_alt, yaw, int(hit.size))
            if best_pose is not None:
                break

        if best_pose is None or best_hit.size == 0:
            # 该盲区簇在当前飞行空间内确实无可行无遮挡视点，跳过它继续尝试其它簇。
            mask = np.ones(len(remaining), dtype=bool)
            for cx, cy in cluster:
                mask &= ~((np.abs(remaining[:, 0] - cx) < 1e-6) & (np.abs(remaining[:, 1] - cy) < 1e-6))
            remaining = remaining[mask]
            continue

        selected.append(best_pose)
        keep = np.ones(len(remaining), dtype=bool)
        keep[best_hit] = False
        remaining = remaining[keep]

    if start_xy is None or len(selected) <= 1:
        return selected

    # 按最近邻重排补看顺序，降低多次调姿补看的转场总航程。
    ordered: list[RelookViewpoint] = []
    pool = list(selected)
    cur_x, cur_y = start_xy
    while pool:
        best_i = min(range(len(pool)), key=lambda i: hypot(pool[i].x - cur_x, pool[i].y - cur_y))
        nxt = pool.pop(best_i)
        ordered.append(nxt)
        cur_x, cur_y = nxt.x, nxt.y
    return ordered
