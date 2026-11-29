import logging
from math import hypot
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from ump.core.models import DiscoveredTarget, KBDelta, PointENU, SystemEvent, WorldKB
from ump.interfaces import MonitorPlugin

logger = logging.getLogger(__name__)
DROP_ZONE_MERGE_RADIUS_M = 2.2


class MonitorConfig(BaseModel):
    model_config = ConfigDict(title="投放区视觉与投送监控参数", allow_inf_nan=False)

    target_label: str = Field(default="drop_zone", min_length=1, title="投放区标签", description="匹配相机上报的标记类别。")
    min_vision_confidence: float = Field(
        default=0.55, ge=0, le=1, title="最低视觉置信度", description="低于此值的视觉观测不入库。",
    )
    vision_merge_radius: float = Field(
        default=2.2, gt=0, title="视觉观测合并半径（米）",
        description="在地面上相距不超过此值的同类观测合并为一条。投送区至少按 2.2 米合并。",
    )
    replan_on_detection: bool = Field(
        default=True, title="视觉发现后触发投送重规划",
        description="开启后，视觉发现投放区会触发规划器重规划并执行切绳投送；关闭后仅做地图登记。",
    )
    low_battery_pct: float = Field(
        default=20.0, ge=0, le=100, title="低电量阈值（%）", description="飞行中低于此值时发出低电量事件。",
    )
    drone_ids: list[str] = Field(default_factory=list, title="监控无人机", description="填入机号。留空时监控全部无人机。")


class VisionDetection(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    label: str
    pose: PointENU
    confidence: float = Field(ge=0, le=1)
    pixel_area: int = Field(gt=0)


class CargoDrop(BaseModel):
    type: Literal["cargo_dropped"]
    pose: PointENU
    drop_pose: PointENU
    in_drop_zone: bool
    zone_id: str | None


class CargoDeliveryMonitor(MonitorPlugin):
    def get_config_model(self) -> type[BaseModel]:
        return MonitorConfig

    async def on_world_tick(self, kb: WorldKB, config: BaseModel) -> tuple[KBDelta | None, list[SystemEvent]]:
        options = MonitorConfig.model_validate(config)
        events = []
        patch: dict[str, Any] = {}
        for drone in kb.drones.values():
            drone_id = drone.drone_id
            if (drone.status not in {"EXECUTING", "HOVERING"} or drone.pose.z <= 0
                    or (options.drone_ids and drone_id not in options.drone_ids)):
                continue
            key = f"cargo_delivery_monitor.low_battery.{drone_id}"
            low = drone.battery_pct < options.low_battery_pct
            if low == kb.blackboard.get(key, False):
                continue
            patch[key] = low
            if low:
                events.append(SystemEvent(
                    event_id=uuid4().hex, event_type="LOW_BATTERY", source=drone_id, severity="WARN",
                    timestamp=kb.timestamp, trigger_replan=True,
                    payload={"drone_id": drone_id, "battery_pct": drone.battery_pct},
                ))
        confirmed = {
            target.target_id for target in kb.targets.values()
            if not target.confirmed and f"drop:{target.target_id}" in kb.completed_items
        }
        if not patch and not confirmed:
            return None, events
        return KBDelta(confirm_target_ids=confirmed, blackboard_patch=patch), events

    async def on_payload_packet(
        self, drone_id: str, packet: dict[str, Any], kb: WorldKB, config: BaseModel,
    ) -> tuple[KBDelta | None, list[SystemEvent]]:
        options = MonitorConfig.model_validate(config)
        if drone_id not in kb.drones or (options.drone_ids and drone_id not in options.drone_ids):
            return None, []
        try:
            if packet.get("type") == "vision_detection" and packet.get("label") == options.target_label:
                return self._observe(drone_id, VisionDetection.model_validate(packet), kb, options)
            if packet.get("type") == "cargo_dropped":
                return self._record_drop(drone_id, CargoDrop.model_validate(packet), kb, options), []
        except ValidationError as exc:
            logger.warning("%s 投送监控遥测无效：%s", drone_id, exc)
        return None, []

    @staticmethod
    def _observe(
        drone_id: str, detection: VisionDetection, kb: WorldKB, options: MonitorConfig,
    ) -> tuple[KBDelta | None, list[SystemEvent]]:
        merge_radius = options.vision_merge_radius
        if detection.label == "drop_zone":
            # 遮挡时也允许同一 1.4 米方形靶心的不同可见部分合并。
            merge_radius = max(merge_radius, DROP_ZONE_MERGE_RADIUS_M)
        if detection.confidence < options.min_vision_confidence or _nearest_zone(
            detection.pose, kb, detection.label, merge_radius,
        ) is not None:
            return None, []
        target = DiscoveredTarget(
            target_id=uuid4().hex, label=detection.label, pose=detection.pose, discovered_by=drone_id,
            confidence=detection.confidence, timestamp=kb.timestamp, requires_inspection=False,
            attributes={"pixel_area": detection.pixel_area},
        )
        return KBDelta(upsert_targets=[target]), [SystemEvent(
            event_id=uuid4().hex, event_type="TARGET_DETECTED", source=target.target_id,
            timestamp=kb.timestamp, trigger_replan=options.replan_on_detection,
            payload={"target_id": target.target_id, "drone_id": drone_id, "label": detection.label},
        )]

    @staticmethod
    def _record_drop(drone_id: str, drop: CargoDrop, kb: WorldKB, options: MonitorConfig) -> KBDelta:
        merge_radius = max(options.vision_merge_radius, DROP_ZONE_MERGE_RADIUS_M)
        target = _nearest_zone(
            drop.pose, kb, options.target_label, merge_radius,
        ) if drop.in_drop_zone else None
        record = {"landing_pose": drop.pose.model_dump(exclude_none=True),
                  "drop_pose": drop.drop_pose.model_dump(exclude_none=True),
                  "in_drop_zone": drop.in_drop_zone, "zone_id": drop.zone_id}
        return KBDelta(
            confirm_target_ids={target.target_id} if target is not None else set(),
            blackboard_patch={"cargo_drops": {**kb.blackboard.get("cargo_drops", {}), drone_id: record}},
        )


def _nearest_zone(point: PointENU, kb: WorldKB, label: str, radius: float) -> DiscoveredTarget | None:
    nearest = None
    threshold = radius
    for target in kb.targets.values():
        if target.label == label:
            distance = hypot(target.pose.x - point.x, target.pose.y - point.y)
            if distance <= threshold:
                nearest, threshold = target, distance
    return nearest
