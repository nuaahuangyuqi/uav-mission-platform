"""仅使用任务 ENU 的二维航段与绕障几何。"""

from dataclasses import dataclass
from heapq import heappop, heappush
from itertools import product
from math import ceil, dist, floor

from shapely import prepare
from shapely.geometry import LineString, Point, Polygon
from shapely.geometry.base import BaseGeometry
from shapely.ops import unary_union

XY = tuple[float, float]


def polygon_for(vertices: list[XY]) -> Polygon:
    polygon = Polygon(vertices)
    if polygon.is_empty or not polygon.is_valid:
        raise ValueError("区域必须是有效的非零面积多边形")
    return polygon


@dataclass(frozen=True)
class FlightSpace:
    fence: Polygon | None
    blocked: BaseGeometry

    def allows(self, start: XY, end: XY) -> bool:
        segment = Point(start) if start == end else LineString((start, end))
        return (self.fence is None or self.fence.covers(segment)) and self.blocked.disjoint(segment)

    def clip_sweep(self, area: Polygon) -> BaseGeometry:
        confined = area if self.fence is None else area.intersection(self.fence)
        # GEOS 裁剪会保留障碍边界端点，微量余量让生成的航段也严格避开边界。
        return confined.difference(self.blocked.buffer(1e-5))

    def backoff(self, start: XY, direction: float, distance: float) -> XY:
        candidate = (start[0] - direction * distance, start[1])
        if self.allows(start, candidate):
            return candidate
        low, high = 0.0, 1.0
        for _ in range(24):
            mid = (low + high) / 2
            point = (start[0] + (candidate[0] - start[0]) * mid, start[1])
            if self.allows(start, point):
                low = mid
            else:
                high = mid
        return start[0] + (candidate[0] - start[0]) * low, start[1]

    def route(self, start: XY, end: XY) -> list[XY]:
        """返回起点之后的航点，包含终点。"""
        if self.allows(start, end):
            return [end]
        if not self.allows(start, start) or not self.allows(end, end):
            raise ValueError(f"转场端点位于禁行区或围栏外：{start} → {end}")
        for step in (0.5, 0.25):
            path = self._grid_route(start, end, step)
            if path:
                return self._simplify(path)
        raise ValueError(f"找不到可通行的绕障航线：{start} → {end}")

    def _grid_route(self, start: XY, end: XY, step: float) -> list[XY] | None:
        if self.fence is not None:
            left, bottom, right, top = self.fence.bounds
        else:
            bounds = [start, end]
            if not self.blocked.is_empty:
                left, bottom, right, top = self.blocked.bounds
                bounds.extend([(left, bottom), (right, top)])
            left, bottom = (min(values) - 2 * step for values in zip(*bounds))
            right, top = (max(values) + 2 * step for values in zip(*bounds))
        limits = (ceil(left / step), ceil(bottom / step), floor(right / step), floor(top / step))
        moves = [(i, j) for i, j in product((-1, 0, 1), repeat=2) if i or j]
        frontier: list[tuple[float, float, XY]] = []
        costs = {start: 0.0}
        parents: dict[XY, XY] = {}

        def offer(point: XY, previous: XY) -> None:
            cost = costs[previous] + dist(previous, point)
            if cost < costs.get(point, float("inf")) and self.allows(previous, point):
                costs[point] = cost
                parents[point] = previous
                heappush(frontier, (cost + dist(point, end), cost, point))

        sx, sy = (round(value / step) for value in start)
        heappush(frontier, (dist(start, end), 0.0, start))
        while frontier:
            _, cost, point = heappop(frontier)
            if cost != costs[point]:
                continue
            if self.allows(point, end):
                path = [end, point]
                while point != start:
                    point = parents[point]
                    path.append(point)
                return list(reversed(path))
            if point == start:
                neighbors = product(range(sx - 1, sx + 2), range(sy - 1, sy + 2))
            else:
                px, py = (round(value / step) for value in point)
                neighbors = ((px + dx, py + dy) for dx, dy in moves)
            for x, y in neighbors:
                if limits[0] <= x <= limits[2] and limits[1] <= y <= limits[3]:
                    offer((x * step, y * step), point)
        return None

    def _simplify(self, path: list[XY]) -> list[XY]:
        result = []
        current = 0
        while current < len(path) - 1:
            next_index = len(path) - 1
            while not self.allows(path[current], path[next_index]):
                next_index -= 1
            result.append(path[next_index])
            current = next_index
        return result


def flight_space(
    altitude: float,
    geofence: list[XY],
    obstacles: list[tuple[list[XY], float | None]],
    no_fly_zones: list[list[XY]],
    clearance: float,
) -> FlightSpace:
    zones = [polygon_for(zone) for zone in no_fly_zones]
    zones.extend(polygon_for(polygon) for polygon, height in obstacles if height is None or height + 0.4 >= altitude)
    fence = polygon_for(geofence) if geofence else None
    blocked = unary_union(zones).buffer(clearance)
    if fence is not None:
        prepare(fence)
    if not blocked.is_empty:
        prepare(blocked)
    return FlightSpace(fence, blocked)
