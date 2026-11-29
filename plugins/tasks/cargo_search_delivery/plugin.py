from collections.abc import Sequence
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field
from shapely.geometry import Polygon

from ump.core.models import FrameConfig, MissionIR, PointENU, SpatialTaskItem, WorldKB
from ump.interfaces import TaskPlugin


class CargoSearchDeliveryConfig(BaseModel):
    model_config = ConfigDict(title="搜索与物资投送参数", allow_inf_nan=False)

    search_polygon: list[tuple[float, float]] = Field(
        default_factory=list,
        title="搜索区域",
        description="待搜索区域顶点列表；若通过外部任务项绘制搜索区域，此处可留空。",
    )
    search_altitude: float = Field(
        default=3.2,
        ge=1.5,
        title="搜索高度（米）",
        description="无人机执行视觉搜索时的离地高度（须不低于 1.5 米）。",
    )
    drop_altitude: float = Field(
        default=2.5,
        ge=1.5,
        title="投送高度（米）",
        description="无人机在投放区上方悬停切绳时的离地高度（须不低于 1.5 米，防止吊挂物资拖地）。",
    )
    target_label: str = Field(
        default="drop_zone",
        min_length=1,
        title="投放区视觉标签",
        description="与监控插件一致的投放区视觉识别标签。",
    )
    min_target_confidence: float = Field(
        default=0.55,
        ge=0,
        le=1,
        title="最低识别置信度",
        description="低于此置信度的视觉检测不触发投送。",
    )
    required_payloads: list[str] = Field(
        default_factory=lambda: ["rgbd_camera", "cargo_dropper"],
        title="所需载荷",
        description="参与机群须同时具备视觉搜索与物资投放载荷。",
    )


class CargoSearchDeliveryTask(TaskPlugin):
    def get_config_model(self) -> type[BaseModel]:
        return CargoSearchDeliveryConfig

    def compile_mission(self, config: BaseModel, frame: FrameConfig, drone_ids: list[str]) -> MissionIR:
        return self.compile_task(config, frame, drone_ids)

    def compile_task(
        self,
        config: BaseModel,
        frame: FrameConfig,
        drone_ids: list[str],
        items: Sequence[SpatialTaskItem] = (),
    ) -> MissionIR:
        options = CargoSearchDeliveryConfig.model_validate(config.model_dump())
        if not (frame.min_alt <= options.drop_altitude <= frame.max_alt):
            raise ValueError(f"投送高度须位于场地限高 [{frame.min_alt}, {frame.max_alt}] 米内")

        compiled = list(items)
        if not compiled:
            if options.search_polygon:
                if len(options.search_polygon) < 3 or not Polygon(options.search_polygon).is_valid:
                    raise ValueError("搜索区域须为有效的非零面积多边形")
                compiled.append(SpatialTaskItem(
                    item_id="search_area",
                    kind="area",
                    geometry=[PointENU(x=x, y=y, z=options.search_altitude) for x, y in options.search_polygon],
                ))
        if not compiled:
            raise ValueError("搜索与物资投送任务至少需要一个搜索区域或外部任务项")

        for index, item in enumerate(compiled):
            metadata = item.metadata.copy()
            names = metadata.get("required_skills", [])
            skill_list = list(names) if isinstance(names, (list, tuple)) and all(isinstance(n, str) for n in names) else []
            if item.kind == "area":
                for req in ("FOV_SEARCH_AREA", "DROP_PAYLOAD"):
                    if req not in skill_list:
                        skill_list.append(req)
            elif item.kind == "point":
                metadata.setdefault("native_skill", "DROP_PAYLOAD")
                if "DROP_PAYLOAD" not in skill_list:
                    skill_list.append("DROP_PAYLOAD")
            metadata["required_skills"] = skill_list
            compiled[index] = item.model_copy(deep=True, update={
                "required_payloads": list(dict.fromkeys([*options.required_payloads, *item.required_payloads])),
                "metadata": metadata,
            })

        return MissionIR(
            mission_id=uuid4().hex,
            task_plugin_id="cargo_search_delivery",
            frame=frame,
            items=compiled,
            assigned_drone_ids=drone_ids,
            is_continuous=False,
            custom_params={
                "drop_altitude": options.drop_altitude,
                "target_label": options.target_label,
                "min_target_confidence": options.min_target_confidence,
                "single_sortie": True,
                "required_skills": ["FOV_SEARCH_AREA", "DROP_PAYLOAD"],
            },
        )

    def evaluate_goal(self, mission: MissionIR, kb: WorldKB) -> tuple[bool, float, dict[str, Any]]:
        target_label = str(mission.custom_params.get("target_label", "drop_zone"))
        min_conf = float(mission.custom_params.get("min_target_confidence", 0.55))

        delivered_drops = [item_id for item_id in kb.completed_items if item_id.startswith("drop:")]
        completed_search_items = [item_id for item_id in kb.completed_items if not item_id.startswith("drop:")]
        discovered_zones = [
            target for target in kb.targets.values()
            if target.label == target_label and target.confidence >= min_conf
        ]
        pending_zones = [
            target.target_id for target in discovered_zones
            if not target.confirmed and f"drop:{target.target_id}" not in kb.completed_items
        ]

        # 单架次判据：所有参与机均已完成一次投送，或无未投送的已发现投放区且每架机要么完成投送要么扫完负责区域。
        drone_count = max(1, len(mission.assigned_drone_ids))
        expected_units = max(len(mission.items), drone_count)
        all_drones_delivered = len(mission.assigned_drone_ids) > 0 and len(delivered_drops) >= drone_count
        achieved = (not pending_zones) and (
            all_drones_delivered or (len(delivered_drops) + len(completed_search_items) >= expected_units)
        )
        progress = 1.0 if achieved else min(
            0.99,
            max(
                len(delivered_drops) / drone_count,
                (len(delivered_drops) + len(completed_search_items)) / expected_units,
            ),
        )
        return achieved, progress, {
            "delivered_drops": delivered_drops,
            "completed_search_items": completed_search_items,
            "pending_zones": pending_zones,
        }
