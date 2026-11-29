import math
from typing import Any

from pydantic import BaseModel, ConfigDict, Field
from shapely.geometry import LineString, Polygon

from ump.core.clock import ClockProvider, MonotonicClock
from ump.core.models import DroneState, KBDelta, PartialProgress, PointENU
from ump.interfaces import SkillPlugin


class PatrolParams(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    polygon: list[tuple[float, float]] = Field(min_length=3)
    altitude: float = Field(gt=0)
    line_spacing: float = Field(default=2.0, gt=0)
    speed: float = Field(default=4.0, gt=0)
    geofence_polygon: list[tuple[float, float]] = Field(default_factory=list)


class PatrolArea(SkillPlugin):
    skill_name = "PATROL_AREA"

    def __init__(self, *, clock: ClockProvider | None = None) -> None:
        self._clock = clock if clock is not None else MonotonicClock()

    def bind_clock(self, clock: ClockProvider) -> None:
        self._clock = clock

    def get_param_model(self) -> type[BaseModel]:
        return PatrolParams

    def compile_fallback(
        self, params: dict[str, Any], drone_state: DroneState, resume_from: PartialProgress | None = None,
    ) -> list[dict[str, Any]]:
        options = PatrolParams.model_validate(params)
        polygon = Polygon(options.polygon)
        if not polygon.is_valid or polygon.area <= 0:
            raise ValueError("扫描多边形无效")
        if options.geofence_polygon:
            fence = Polygon(options.geofence_polygon)
            if not fence.is_valid or not fence.covers(polygon):
                raise ValueError("扫描区域必须完整位于有效围栏内")
        steps = [
            {"skill_name": "GOTO", "params": {"x": x, "y": y, "z": options.altitude, "speed": options.speed}}
            for x, y in scan_waypoints(polygon, options.line_spacing)
        ]
        offset = resume_from.completed_steps if resume_from is not None else 0
        if resume_from is not None and len(steps) != resume_from.total_steps:
            raise ValueError("续扫路线和原扫描步数不一致")
        return steps[offset:]

    def build_progress_delta(
        self, item_id: str | None, completed_steps: int, total_steps: int,
        completed_sub_cmds: list[dict[str, Any]],
    ) -> KBDelta | None:
        if item_id is None:
            return None
        completed = [PointENU.model_validate(step["params"]) for step in completed_sub_cmds]
        visited = {item_id: self._clock.now()} if completed_steps else {}
        return KBDelta(
            upsert_partial_progress={item_id: PartialProgress(
                item_id=item_id, completed_steps=completed_steps, total_steps=total_steps,
                completed_waypoints=completed,
            )},
            update_coverage={item_id: completed_steps / total_steps if total_steps else 1.0},
            update_last_visited=visited,
            mark_items_completed=[item_id] if completed_steps == total_steps else [],
        )


def scan_waypoints(polygon: Polygon, spacing: float) -> list[tuple[float, float]]:
    min_x, min_y, max_x, max_y = polygon.bounds
    height = max_y - min_y
    rows = max(1, math.ceil(height / spacing))
    first_y = min_y + (height - (rows - 1) * spacing) / 2
    waypoints = []
    for index in range(rows):
        y = first_y + index * spacing
        clipped = polygon.intersection(LineString([(min_x, y), (max_x, y)]))
        segments = (clipped,) if isinstance(clipped, LineString) else getattr(clipped, "geoms", ())
        spans = sorted(
            (segment.bounds[0], segment.bounds[2])
            for segment in segments if isinstance(segment, LineString) and not segment.is_empty
        )
        # 每行按交点排序，交替换向。凹多边形的一行可能包含多个有效线段。
        ordered = spans if index % 2 == 0 else [(right, left) for left, right in reversed(spans)]
        waypoints.extend((x, y) for span in ordered for x in span)
    return waypoints
