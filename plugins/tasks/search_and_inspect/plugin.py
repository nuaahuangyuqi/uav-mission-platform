from collections.abc import Sequence
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field
from shapely.geometry import Polygon

from ump.core.models import FrameConfig, MissionIR, PointENU, SpatialTaskItem, WorldKB
from ump.interfaces import TaskPlugin


class SearchConfig(BaseModel):
    model_config = ConfigDict(title="搜索与巡检参数", allow_inf_nan=False)

    search_polygon: list[tuple[float, float]] = Field(default_factory=list, title="搜索区域")
    search_altitude: float = Field(default=3.0, gt=0, title="搜索高度（米）", description="无人机扫描区域时的离地高度。")
    min_target_confidence: float = Field(default=0.0, ge=0, le=1, title="最低目标置信度")
    inspection_points: list[PointENU] = Field(default_factory=list, title="巡检点")
    required_payloads: list[str] = Field(
        default_factory=list, title="所需载荷", description="填入机群上报的载荷标识，例如 camera（相机）。可留空。"
    )
    continuous: bool = Field(
        default=False, title="持续循环巡逻", description="开启后任务链首尾相接持续执行，直到急停或低电返航。"
    )


class SearchAndInspect(TaskPlugin):
    def get_config_model(self) -> type[BaseModel]:
        return SearchConfig

    def compile_mission(self, config: BaseModel, frame: FrameConfig, drone_ids: list[str]) -> MissionIR:
        return self.compile_task(config, frame, drone_ids)

    def compile_task(
        self, config: BaseModel, frame: FrameConfig, drone_ids: list[str],
        items: Sequence[SpatialTaskItem] = (),
    ) -> MissionIR:
        options = SearchConfig.model_validate(config.model_dump())
        compiled = list(items)
        if not compiled:
            if options.search_polygon:
                if len(options.search_polygon) < 3 or not Polygon(options.search_polygon).is_valid:
                    raise ValueError("搜索区域须为有效的非零面积多边形")
                compiled.append(SpatialTaskItem(
                    item_id="search_area", kind="area",
                    geometry=[PointENU(x=x, y=y, z=options.search_altitude) for x, y in options.search_polygon],
                ))
            compiled.extend(
                SpatialTaskItem(item_id=f"inspection_{index}", kind="point", geometry=[point])
                for index, point in enumerate(options.inspection_points, 1)
            )
        if not compiled:
            raise ValueError("搜索巡检至少需要一个外部任务项、搜索区域或巡检点")

        skills = {"area": "PATROL_AREA", "point": "INSPECT_POINT"}
        for index, item in enumerate(compiled):
            metadata = item.metadata.copy()
            native = metadata.get("native_skill")
            skill = native if isinstance(native, str) and native else skills.get(item.kind)
            if skill:
                names = metadata.get("required_skills", [])
                if isinstance(names, (list, tuple)) and all(isinstance(name, str) for name in names):
                    metadata["required_skills"] = list(dict.fromkeys([*names, skill]))
            compiled[index] = item.model_copy(deep=True, update={
                "required_payloads": list(dict.fromkeys([*options.required_payloads, *item.required_payloads])),
                "metadata": metadata,
            })
        return MissionIR(
            mission_id=uuid4().hex, task_plugin_id="search_and_inspect", frame=frame,
            items=compiled, assigned_drone_ids=drone_ids, is_continuous=options.continuous,
            custom_params={"min_target_confidence": options.min_target_confidence},
        )

    def evaluate_goal(self, mission: MissionIR, kb: WorldKB) -> tuple[bool, float, dict[str, Any]]:
        pending = [item.item_id for item in mission.items if item.item_id not in kb.completed_items]
        minimum = mission.custom_params.get("min_target_confidence", 0.0)
        targets = [
            target for target in kb.targets.values() if target.requires_inspection and target.confidence >= minimum
        ]
        unconfirmed = [target.target_id for target in targets if not target.confirmed]
        total_count = len(mission.items) + len(targets)
        done_count = total_count - len(pending) - len(unconfirmed)
        return not pending and not unconfirmed, done_count / total_count if total_count else 1.0, {
            "pending_items": pending, "unconfirmed_targets": unconfirmed,
        }
