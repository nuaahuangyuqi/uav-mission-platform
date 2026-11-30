from collections import deque
from dataclasses import dataclass, field
from heapq import heappop, heappush
from math import dist
from random import Random

import numpy as np
import pybullet as p
from scipy.ndimage import find_objects, label
from shapely import contains_xy, union_all
from shapely.geometry import Polygon

from .scene import XY, Obstacle, PersonConfig

RADIUS = 0.45
GRID_STEP = 0.5
Cell = tuple[int, int]
COLORS = {"blue": (0, 0, 1, 1), "red": (1, 0, 0, 1)}


@dataclass
class Person:
    color: str
    speed: float
    cell: Cell
    position: XY
    route: deque[Cell] = field(default_factory=deque)
    body: int = -1


class Persons:
    def __init__(self, config: PersonConfig, obstacles: list[Obstacle]) -> None:
        self.rng = Random(config.person_seed)
        area = Polygon(config.polygon)
        min_x, min_y, max_x, max_y = area.bounds
        self.xs = np.arange(min_x, max_x, GRID_STEP)
        self.ys = np.arange(min_y, max_y, GRID_STEP)
        # 四邻接连线上的任一点距某端点至多半格，网格端点多留半格净空。
        clearance = RADIUS + GRID_STEP / 2
        blocked = union_all([Polygon(obstacle.polygon) for obstacle in obstacles]).buffer(clearance)
        free = area.buffer(-clearance).difference(blocked)
        self.regions, _ = label(contains_xy(free, self.xs[:, None], self.ys[None, :]))
        self.cells_by_region: dict[int, list[Cell]] = {}
        for region, bounds in enumerate(find_objects(self.regions), start=1):
            x_slice, y_slice = bounds
            cells = np.argwhere(self.regions[bounds] == region)
            self.cells_by_region[region] = [(int(x) + x_slice.start, int(y) + y_slice.start) for x, y in cells]
        spawn_cells = [cell for cells in self.cells_by_region.values() for cell in cells]
        self.rng.shuffle(spawn_cells)
        self.people: list[Person] = []
        for color, count, speed in (
            ("blue", config.friendly_count, config.friendly_speed),
            ("red", config.intruder_count, config.intruder_speed),
        ):
            for _ in range(count):
                while spawn_cells:
                    cell = spawn_cells.pop()
                    xy = self.xy(cell)
                    if all(dist(xy, person.position) > 2 * RADIUS for person in self.people):
                        self.people.append(Person(color, speed, cell, xy))
                        break
                else:
                    raise ValueError("仓库过道没有足够的人员初始位置")

    def xy(self, cell: Cell) -> XY:
        x, y = cell
        return float(self.xs[x]), float(self.ys[y])

    def attach(self, client: int) -> None:
        # 重建 Bullet 世界时重新挂载视觉体，漫游位置与路径保持在逻辑层。
        visuals = {
            color: p.createVisualShape(p.GEOM_SPHERE, radius=RADIUS, rgbaColor=rgba, physicsClientId=client)
            for color, rgba in COLORS.items()
        }
        for person in self.people:
            person.body = p.createMultiBody(
                baseVisualShapeIndex=visuals[person.color], basePosition=(*person.position, RADIUS),
                physicsClientId=client,
            )

    def step(self, client: int, dt: float) -> None:
        for person in self.people:
            distance_left = person.speed * dt
            while distance_left > 1e-9:
                if not person.route:
                    cells = self.cells_by_region[int(self.regions[person.cell])]
                    if len(cells) == 1:
                        break
                    goal = self.rng.choice(cells)
                    if goal == person.cell:
                        continue
                    person.route = self._route(person.cell, goal)
                next_cell = person.route[0]
                waypoint = self.xy(next_cell)
                length = dist(person.position, waypoint)
                if distance_left >= length:
                    person.position = waypoint
                    person.cell = person.route.popleft()
                    distance_left -= length
                else:
                    x, y = person.position
                    ratio = distance_left / length
                    person.position = (x + (waypoint[0] - x) * ratio, y + (waypoint[1] - y) * ratio)
                    distance_left = 0
            p.resetBasePositionAndOrientation(
                person.body, (*person.position, RADIUS), (0, 0, 0, 1), physicsClientId=client,
            )

    def _route(self, start: Cell, goal: Cell) -> deque[Cell]:
        queue = [(0, 0, start)]
        previous: dict[Cell, Cell] = {}
        cost = {start: 0}
        region = self.regions[start]
        width, height = self.regions.shape
        while queue:
            _, steps, current = heappop(queue)
            if current == goal:
                route = deque()
                while current != start:
                    route.appendleft(current)
                    current = previous[current]
                return route
            if steps != cost[current]:
                continue
            x, y = current
            for neighbor in ((x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1)):
                nx, ny = neighbor
                if not (0 <= nx < width and 0 <= ny < height) or self.regions[neighbor] != region:
                    continue
                next_steps = steps + 1
                if neighbor in cost and cost[neighbor] <= next_steps:
                    continue
                previous[neighbor], cost[neighbor] = current, next_steps
                heuristic = abs(nx - goal[0]) + abs(ny - goal[1])
                heappush(queue, (next_steps + heuristic, next_steps, neighbor))
        raise ValueError("网格中同一连通区的两点之间找不到漫游路径")
