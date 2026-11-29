from typing import Any

from ump.algorithms.fov_search import SearchParams, Waypoint, goto_params, search_space, sweep_route, transit_waypoints
from ump.core.clock import ClockProvider, MonotonicClock
from ump.core.models import DroneState, KBDelta, PartialProgress, PointENU
from ump.interfaces import SkillPlugin


class FovSearchArea(SkillPlugin):
    skill_name = "FOV_SEARCH_AREA"

    def __init__(self) -> None:
        self._clock: ClockProvider = MonotonicClock()

    def bind_clock(self, clock: ClockProvider) -> None:
        self._clock = clock

    def get_param_model(self) -> type[SearchParams]:
        return SearchParams

    def compile_fallback(
        self, params: dict[str, Any], drone_state: DroneState, resume_from: PartialProgress | None = None,
    ) -> list[dict[str, Any]]:
        options = SearchParams.model_validate(params)
        space = search_space(options)
        route = sweep_route(options, space)
        # 独立调用时记录首个接入航点。由规划器编排时，接入点固定在原扫描起点。
        origin = drone_state.pose
        if resume_from is not None and resume_from.completed_waypoints:
            origin = resume_from.completed_waypoints[0]
        entry = options.entry_xy if options.entry_xy is not None else (origin.x, origin.y)
        if entry != route[0].xy:
            ingress = transit_waypoints(space, entry, route[0].xy)
            route = [Waypoint(entry, ingress[0].yaw), *ingress[:-1], *route]
        offset = resume_from.completed_steps if resume_from is not None else 0
        if resume_from is not None and resume_from.total_steps != len(route):
            raise ValueError("续扫路线与原扫描步数不一致")
        return [
            {"skill_name": "GOTO", "params": goto_params(waypoint, options.altitude, options.speed)}
            for waypoint in route[offset:]
        ]

    def build_progress_delta(
        self, item_id: str | None, completed_steps: int, total_steps: int,
        completed_sub_cmds: list[dict[str, Any]],
    ) -> KBDelta | None:
        if item_id is None:
            return None
        return KBDelta(
            upsert_partial_progress={item_id: PartialProgress(
                item_id=item_id, completed_steps=completed_steps, total_steps=total_steps,
                completed_waypoints=[PointENU.model_validate(step["params"]) for step in completed_sub_cmds],
            )},
            update_coverage={item_id: completed_steps / total_steps},
            update_last_visited={item_id: self._clock.now()} if completed_steps else {},
            mark_items_completed=[item_id] if completed_steps == total_steps else [],
        )
