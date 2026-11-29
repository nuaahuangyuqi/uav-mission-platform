from collections.abc import Sequence
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field
from shapely.geometry import Polygon

from ump.core.models import FrameConfig, MissionIR, PointENU, SpatialTaskItem, WorldKB
from ump.interfaces import TaskPlugin


class ReconConfirmDeliveryConfig(BaseModel):
    model_config = ConfigDict(title="异构侦察查证与物资投送参数", allow_inf_nan=False)

    search_polygon: list[tuple[float, float]] = Field(
        default_factory=list,
        title="搜索区域",
        description="待搜索区域顶点列表；若通过外部任务项绘制搜索区域，此处可留空。",
    )
    search_altitude: float = Field(
        default=4.0,
        ge=1.5,
        title="搜索高度（米）",
        description="搜索机执行分区扫描与盲区补看时的离地高度（须不低于 1.5 米）。",
    )
    confirm_altitude: float = Field(
        default=3.2,
        ge=1.5,
        title="查证高度（米）",
        description="搜索机抵近投放区悬停查证时的离地高度（须不低于 1.5 米）。",
    )
    drop_altitude: float = Field(
        default=2.5,
        ge=1.5,
        title="投送高度（米）",
        description="投送机在投放区上方悬停切绳时的离地高度（须不低于 1.5 米）。",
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
        description="低于此置信度的视觉检测不触发查证与投送。",
    )
    target_coverage_ratio: float = Field(
        default=0.94,
        ge=0,
        le=1,
        title="目标视觉覆盖率",
        description="结合真实已搜索网格判断盲区是否清除的参考覆盖率阈值。",
    )
    max_relook_rounds: int = Field(
        default=2,
        ge=0,
        le=5,
        title="运行期最大盲区补看轮次",
        description="运行期参考未搜索区域动态调姿补看的最大轮次。",
    )


class ReconConfirmDeliveryTask(TaskPlugin):
    def get_config_model(self) -> type[BaseModel]:
        return ReconConfirmDeliveryConfig

    def compile_mission(self, config: BaseModel, frame: FrameConfig, drone_ids: list[str]) -> MissionIR:
        return self.compile_task(config, frame, drone_ids)

    def compile_task(
        self,
        config: BaseModel,
        frame: FrameConfig,
        drone_ids: list[str],
        items: Sequence[SpatialTaskItem] = (),
    ) -> MissionIR:
        options = ReconConfirmDeliveryConfig.model_validate(config.model_dump())
        for name, alt in (
            ("搜索高度", options.search_altitude),
            ("查证高度", options.confirm_altitude),
            ("投送高度", options.drop_altitude),
        ):
            if not (frame.min_alt <= alt <= frame.max_alt):
                raise ValueError(f"{name}须位于场地限高 [{frame.min_alt}, {frame.max_alt}] 米内")

        compiled = list(items)
        if not compiled and options.search_polygon:
            if len(options.search_polygon) < 3 or not Polygon(options.search_polygon).is_valid:
                raise ValueError("搜索区域须为有效的非零面积多边形")
            compiled.append(SpatialTaskItem(
                item_id="search_area",
                kind="area",
                geometry=[PointENU(x=x, y=y, z=options.search_altitude) for x, y in options.search_polygon],
            ))
        if not compiled:
            raise ValueError("异构侦察查证与物资投送任务至少需要一个搜索区域或外部任务项")

        # 异构能力拆分：area 任务项仅要求搜索机载荷与扫描技能，投送能力在机群并集层校验，
        # 避免 Validator 误要求同一架无人机同时挂载相机与货箱。
        for index, item in enumerate(compiled):
            metadata = item.metadata.copy()
            raw_skills = metadata.get("required_skills", [])
            skill_list = (
                list(raw_skills)
                if isinstance(raw_skills, (list, tuple)) and all(isinstance(n, str) for n in raw_skills)
                else []
            )
            required_payloads = list(item.required_payloads)
            if item.kind == "area":
                if "FOV_SEARCH_AREA" not in skill_list:
                    skill_list.append("FOV_SEARCH_AREA")
                if "rgbd_camera" not in required_payloads:
                    required_payloads.append("rgbd_camera")
            elif item.kind == "point":
                metadata.setdefault("native_skill", "DROP_PAYLOAD")
                if "DROP_PAYLOAD" not in skill_list:
                    skill_list.append("DROP_PAYLOAD")
                if "cargo_dropper" not in required_payloads:
                    required_payloads.append("cargo_dropper")
            metadata["required_skills"] = skill_list
            compiled[index] = item.model_copy(deep=True, update={
                "required_payloads": list(dict.fromkeys(required_payloads)),
                "metadata": metadata,
            })

        return MissionIR(
            mission_id=uuid4().hex,
            task_plugin_id="recon_confirm_delivery",
            frame=frame,
            items=compiled,
            assigned_drone_ids=drone_ids,
            is_continuous=False,
            custom_params={
                "search_altitude": options.search_altitude,
                "confirm_altitude": options.confirm_altitude,
                "drop_altitude": options.drop_altitude,
                "target_label": options.target_label,
                "min_target_confidence": options.min_target_confidence,
                "target_coverage_ratio": options.target_coverage_ratio,
                "max_relook_rounds": options.max_relook_rounds,
                "required_skills": ["FOV_SEARCH_AREA", "INSPECT_POINT", "DROP_PAYLOAD"],
            },
        )

    def evaluate_goal(self, mission: MissionIR, kb: WorldKB) -> tuple[bool, float, dict[str, Any]]:
        target_label = str(mission.custom_params.get("target_label", "drop_zone"))
        min_conf = float(mission.custom_params.get("min_target_confidence", 0.55))
        target_cov = float(mission.custom_params.get("target_coverage_ratio", 0.94))

        delivered_drops = sorted(item_id for item_id in kb.completed_items if item_id.startswith("drop:"))
        confirmed_items = sorted(item_id for item_id in kb.completed_items if item_id.startswith("confirm:"))
        discovered = [
            target for target in kb.targets.values()
            if target.label == target_label and target.confidence >= min_conf
        ]
        pending_targets = [
            target.target_id for target in discovered
            if f"drop:{target.target_id}" not in kb.completed_items
        ]

        carriers = [
            drone_id for drone_id in mission.assigned_drone_ids
            if drone_id in kb.drones
            and "cargo_dropper" in kb.drones[drone_id].payloads
            and "DROP_PAYLOAD" in kb.drones[drone_id].capabilities
        ]
        scouts = [
            drone_id for drone_id in mission.assigned_drone_ids
            if drone_id in kb.drones
            and "rgbd_camera" in kb.drones[drone_id].payloads
            and drone_id not in carriers
        ]
        expected_parts = max(1, len(scouts))
        ratios = kb.blackboard.get("visual_coverage_ratio", {})

        area_items = [item for item in mission.items if item.kind == "area"]
        area_done = 0
        for item in area_items:
            part_count = sum(1 for done in kb.completed_items if done.startswith(f"{item.item_id}__part_"))
            ratio = float(ratios.get(item.item_id, 0.0)) if isinstance(ratios, dict) else 0.0
            if (
                item.item_id in kb.completed_items
                or part_count >= expected_parts
                or (target_cov > 0 and ratio >= target_cov)
            ):
                area_done += 1

        all_areas_done = area_done >= len(area_items)
        all_carriers_delivered = len(carriers) > 0 and len(delivered_drops) >= len(carriers)
        achieved = (not pending_targets) and all_areas_done and (all_carriers_delivered or not discovered)

        area_prog = area_done / max(1, len(area_items))
        drop_prog = len(delivered_drops) / max(1, len(carriers)) if carriers else 1.0
        progress = 1.0 if achieved else min(0.99, 0.5 * area_prog + 0.5 * drop_prog)
        return achieved, progress, {
            "delivered_drops": delivered_drops,
            "confirmed_items": confirmed_items,
            "pending_targets": pending_targets,
            "areas_completed": area_done,
            "areas_total": len(area_items),
        }
