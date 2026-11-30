from math import hypot
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from shapely import intersects_xy
from shapely.geometry import Polygon

from ump.core.models import DiscoveredTarget, KBDelta, PointENU, SystemEvent, WorldKB
from ump.interfaces import MonitorPlugin

MARKERS = {
    "blue_ball": ("friendly", "友方人员", "#3b9eff", "友方人员"),
    "red_ball": ("intruder", "外来人员", "#ff4d4f", "在区"),
}


class WarehouseMonitorConfig(BaseModel):
    model_config = ConfigDict(title="仓库视觉监控参数", allow_inf_nan=False)

    base_gate: float = Field(default=1.0, gt=0, title="同色观测基础合并半径（米）")
    max_gate: float = Field(default=4.0, gt=0, title="同色观测最大合并半径（米）")
    max_speed: float = Field(default=0.9, ge=0, title="关联时的最大移动速度（米/秒）")
    low_battery_pct: float = Field(default=20.0, ge=0, le=100, title="低电量阈值（%）")


class Detection(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    label: Literal["blue_ball", "red_ball"]
    pose: PointENU
    confidence: float = Field(ge=0, le=1)
    frame_timestamp: float | None = None


class WarehouseSecurityMonitor(MonitorPlugin):
    def get_config_model(self) -> type[BaseModel]:
        return WarehouseMonitorConfig

    async def on_payload_packet(
        self, drone_id: str, packet: dict[str, Any], kb: WorldKB, config: BaseModel,
    ) -> tuple[KBDelta | None, list[SystemEvent]]:
        label = packet.get("label")
        if packet.get("type") != "vision_detection" or not isinstance(label, str) or label not in MARKERS:
            return None, []
        try:
            detection = Detection.model_validate(packet)
        except ValidationError:
            return None, []
        point = detection.pose
        areas = kb.blackboard.get("task_area_polygons", {})
        if not any(intersects_xy(Polygon(polygon), point.x, point.y) for polygon in areas.values()):
            return None, []
        options = WarehouseMonitorConfig.model_validate(config.model_dump())
        category, name, color, status = MARKERS[detection.label]
        peers = []
        for target in kb.targets.values():
            if target.attributes.get("category") != category:
                continue
            frames = target.attributes.get("observation_frames", {})
            # 同一相机帧里的两个连通域来自两处不同观测，不能占用同一个标注。
            if detection.frame_timestamp is not None and frames.get(drone_id) == detection.frame_timestamp:
                continue
            elapsed = max(0, kb.timestamp - target.timestamp)
            gate = min(options.max_gate, options.base_gate + options.max_speed * elapsed)
            distance = hypot(point.x - target.pose.x, point.y - target.pose.y)
            if distance <= gate:
                peers.append((distance, target.target_id, target))
        latest = min(peers)[2] if peers else None
        frames = dict(latest.attributes.get("observation_frames", {})) if latest is not None else {}
        if detection.frame_timestamp is not None:
            frames[drone_id] = detection.frame_timestamp
        return KBDelta(upsert_targets=[DiscoveredTarget(
            target_id=latest.target_id if latest is not None else uuid4().hex,
            label=name, pose=point, confidence=detection.confidence, discovered_by=drone_id,
            confirmed=category == "friendly", requires_inspection=False, timestamp=kb.timestamp,
            attributes={"category": category, "status": "detected", "marker_color": color,
                        "status_text": status, "observation_frames": frames},
        )]), []

    async def on_world_tick(self, kb: WorldKB, config: BaseModel) -> tuple[KBDelta | None, list[SystemEvent]]:
        options = WarehouseMonitorConfig.model_validate(config.model_dump())
        changes: dict[str, Any] = {}
        events = []
        for drone_id, drone in kb.drones.items():
            if drone.status not in {"EXECUTING", "HOVERING"} or drone.pose.z <= 0:
                continue
            low = drone.battery_pct < options.low_battery_pct
            key = f"warehouse_security_monitor.low.{drone_id}"
            if low != kb.blackboard.get(key, False):
                changes[key] = low
                if low:
                    events.append(SystemEvent(
                        event_id=uuid4().hex, event_type="LOW_BATTERY", source=drone_id,
                        severity="WARN", timestamp=kb.timestamp, trigger_replan=True,
                        payload={"drone_id": drone_id, "battery_pct": drone.battery_pct},
                    ))
        return (KBDelta(blackboard_patch=changes) if changes else None), events
