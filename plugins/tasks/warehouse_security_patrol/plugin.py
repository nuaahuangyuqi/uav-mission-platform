from collections.abc import Sequence
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field
from shapely.geometry import Polygon

from ump.core.models import FrameConfig, MissionIR, PointENU, SpatialTaskItem, WorldKB
from ump.interfaces import TaskPlugin


class WarehousePatrolConfig(BaseModel):
    model_config = ConfigDict(title="仓库巡检参数", allow_inf_nan=False)

    warehouse_polygon: list[tuple[float, float]] = Field(
        default_factory=lambda: [(-40, -40), (40, -40), (40, 40), (-40, 40)],
        min_length=3, title="仓库巡检区", description="按边界顺序填写凸多边形的 ENU 顶点。",
    )
    patrol_altitude: float = Field(
        default=4.2, gt=0, title="巡检高度（米）", description="须高于巡检区障碍物并保留净空。",
    )
    patrol_duration_sec: float = Field(
        default=180.0, gt=0, title="巡检时长（秒）", description="从任务开始按逻辑时钟计时，到点开始返航。",
    )
    patrol_speed: float = Field(
        default=3.5, gt=0, title="巡检速度（米/秒）", description="各架无人机执行扫描航段时的速度。",
    )
    required_payloads: list[str] = Field(
        default_factory=lambda: ["rgbd_camera"], title="所需载荷", description="巡检机须挂载的设备名称。",
    )


class WarehouseSecurityPatrol(TaskPlugin):
    goal_triggers_replan = True

    def get_config_model(self) -> type[BaseModel]:
        return WarehousePatrolConfig

    def compile_mission(self, config: BaseModel, frame: FrameConfig, drone_ids: list[str]) -> MissionIR:
        return self.compile_task(config, frame, drone_ids)

    def compile_task(
        self, config: BaseModel, frame: FrameConfig, drone_ids: list[str],
        items: Sequence[SpatialTaskItem] = (),
    ) -> MissionIR:
        options = WarehousePatrolConfig.model_validate(config.model_dump())
        if items and (len(items) != 1 or items[0].kind != "area"):
            raise ValueError("仓库巡检需要一个面状任务区")
        points = [(point.x, point.y) for point in items[0].geometry] if items else options.warehouse_polygon
        if len(points) < 3:
            raise ValueError("仓库巡检区需要至少三个顶点")
        polygon = Polygon(points)
        if not polygon.is_valid or not polygon.equals(polygon.convex_hull):
            raise ValueError("仓库巡检区须为有效的凸多边形")
        area = items[0] if items else SpatialTaskItem(item_id="warehouse", kind="area", geometry=[])
        area = area.model_copy(update={
            "geometry": [PointENU(x=x, y=y, z=options.patrol_altitude) for x, y in points],
            "required_payloads": list(dict.fromkeys([*options.required_payloads, *area.required_payloads])),
        })
        return MissionIR(
            mission_id=uuid4().hex, task_plugin_id="warehouse_security_patrol",
            frame=frame, items=[area], assigned_drone_ids=drone_ids, is_continuous=False,
            custom_params={
                "warehouse_polygon": points, "patrol_altitude": options.patrol_altitude,
                "patrol_duration_sec": options.patrol_duration_sec, "patrol_speed": options.patrol_speed,
                "required_skills": ["PATROL_AREA"],
            },
        )

    def evaluate_goal(self, mission: MissionIR, kb: WorldKB) -> tuple[bool, float, dict[str, Any]]:
        duration = float(mission.custom_params["patrol_duration_sec"])
        remaining = max(0.0, duration - kb.elapsed_sec)
        return remaining == 0, min(kb.elapsed_sec / duration, 1.0), {
            "remaining_sec": remaining,
            "friendly_count": sum(target.attributes.get("category") == "friendly" for target in kb.targets.values()),
            "intruder_count": sum(target.attributes.get("category") == "intruder" for target in kb.targets.values()),
        }
