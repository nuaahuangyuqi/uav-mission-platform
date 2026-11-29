import logging
from math import dist, floor, hypot
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from shapely.geometry import Polygon, box

from ump.core.models import DiscoveredTarget, KBDelta, PointENU, SystemEvent, WorldKB
from ump.interfaces import MonitorPlugin


logger = logging.getLogger(__name__)


class VirtualTarget(BaseModel):
    model_config = ConfigDict(title="虚拟目标")

    target_id: str = Field(min_length=1, title="目标标识", description="同一任务内请使用不同的标识。")
    label: str = Field(default="虚拟目标", title="显示名称")
    point: PointENU = Field(title="目标位置")


class VisionDetection(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    type: Literal["vision_detection"]
    label: str = Field(min_length=1)
    pose: PointENU
    confidence: float = Field(ge=0, le=1)
    pixel_area: int = Field(gt=0)


class CameraCoverage(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    footprint: list[tuple[float, float]] = Field(min_length=4, max_length=4)
    ground_points: list[tuple[float, float]]
    cell_size_m: float = Field(gt=0)


class MonitorConfig(BaseModel):
    model_config = ConfigDict(title="监控参数", allow_inf_nan=False)

    targets: list[VirtualTarget] = Field(
        default_factory=list, title="虚拟目标", description="无人机进入探测范围后会发现这些目标。可留空。"
    )
    detection_radius: float = Field(default=1.0, gt=0, title="探测半径（米）")
    enable_rgbd: bool = Field(default=False, title="启用 RGB-D 目标发现")
    replan_on_vision: bool = Field(default=True, title="视觉发现后插入巡检")
    min_vision_confidence: float = Field(default=0.55, ge=0, le=1, title="最低视觉置信度")
    vision_merge_radius: float = Field(default=0.75, gt=0, title="同一视觉目标合并半径（米）")
    low_battery_pct: float = Field(default=20.0, ge=0, le=100, title="低电量阈值（%）")
    drone_ids: list[str] = Field(
        default_factory=list, title="监控无人机", description="填入无人机标识，例如 uav_1。留空时监控全部无人机。"
    )


class VirtualTargetAndBattery(MonitorPlugin):
    def get_config_model(self) -> type[BaseModel]:
        return MonitorConfig

    def default_payload_config(self, payloads: frozenset[str]) -> MonitorConfig | None:
        if "rgbd_camera" in payloads:
            return MonitorConfig(enable_rgbd=True, replan_on_vision=False, low_battery_pct=0)
        return None

    async def on_world_tick(self, kb: WorldKB, config: BaseModel) -> tuple[KBDelta | None, list[SystemEvent]]:
        options = config if isinstance(config, MonitorConfig) else MonitorConfig.model_validate(config.model_dump())
        drones = [
            drone for drone in kb.drones.values()
            if drone.status in {"EXECUTING", "HOVERING", "IDLE"} and drone.pose.z > 0
            and (not options.drone_ids or drone.drone_id in options.drone_ids)
        ]
        targets = []
        low_markers = {}
        events = []
        for target in options.targets:
            if target.target_id in kb.targets:
                continue
            for drone in drones:
                pose, point = drone.pose, target.point
                if dist((pose.x, pose.y, pose.z), (point.x, point.y, point.z)) > options.detection_radius:
                    continue
                targets.append(DiscoveredTarget(
                    target_id=target.target_id, label=target.label, pose=point, confidence=1.0,
                    discovered_by=drone.drone_id, timestamp=kb.timestamp,
                ))
                events.append(SystemEvent(
                    event_id=uuid4().hex, event_type="TARGET_DETECTED", source=target.target_id,
                    timestamp=kb.timestamp, trigger_replan=True,
                    payload={"target_id": target.target_id, "drone_id": drone.drone_id},
                ))
                break

        for drone in drones:
            marker = f"virtual_target_and_battery.low_battery.{drone.drone_id}"
            low = drone.battery_pct < options.low_battery_pct
            if low == kb.blackboard.get(marker, False):
                continue
            low_markers[marker] = low
            if low:
                events.append(SystemEvent(
                    event_id=uuid4().hex, event_type="LOW_BATTERY", source=drone.drone_id,
                    timestamp=kb.timestamp, severity="WARN", trigger_replan=True,
                    payload={"drone_id": drone.drone_id, "battery_pct": drone.battery_pct},
                ))
        delta = KBDelta(upsert_targets=targets, blackboard_patch=low_markers) if targets or low_markers else None
        return delta, events

    async def on_payload_packet(
        self, drone_id: str, packet: dict[str, Any], kb: WorldKB, config: BaseModel,
    ) -> tuple[KBDelta | None, list[SystemEvent]]:
        options = config if isinstance(config, MonitorConfig) else MonitorConfig.model_validate(config.model_dump())
        drone = kb.drones.get(drone_id)
        if ((options.drone_ids and drone_id not in options.drone_ids) or drone is None
                or drone.status not in {"IDLE", "EXECUTING", "HOVERING", "RTL"}):
            return None, []
        if packet.get("type") == "camera_coverage":
            try:
                coverage = CameraCoverage.model_validate(packet)
            except ValidationError as exc:
                logger.warning("%s 相机覆盖包无效：%s", drone_id, exc)
                return None, []
            return _coverage_delta(drone_id, coverage, kb, drone.status != "IDLE"), []
        if not options.enable_rgbd or packet.get("type") != "vision_detection":
            return None, []
        if options.replan_on_vision and (drone.status not in {"EXECUTING", "HOVERING"} or drone.pose.z <= 0):
            return None, []
        try:
            detection = VisionDetection.model_validate(packet)
        except ValidationError as exc:
            logger.warning("%s 视觉检测包无效：%s", drone_id, exc)
            return None, []
        point = detection.pose
        if detection.confidence < options.min_vision_confidence or any(
            target.label == detection.label and hypot(target.pose.x - point.x, target.pose.y - point.y)
            <= options.vision_merge_radius for target in kb.targets.values()
        ):
            return None, []

        target = DiscoveredTarget(
            target_id=uuid4().hex, label=detection.label, pose=point,
            confidence=detection.confidence, discovered_by=drone_id, timestamp=kb.timestamp,
            requires_inspection=options.replan_on_vision,
            attributes={"pixel_area": detection.pixel_area},
        )
        event = SystemEvent(
            event_id=uuid4().hex, event_type="TARGET_DETECTED", source=target.target_id,
            timestamp=kb.timestamp, trigger_replan=options.replan_on_vision,
            payload={"target_id": target.target_id, "drone_id": drone_id},
        )
        return KBDelta(upsert_targets=[target]), [event]


def _coverage_delta(drone_id: str, coverage: CameraCoverage, kb: WorldKB, airborne: bool) -> KBDelta | None:
    board = kb.blackboard
    footprints = board.get("camera_footprints", {})
    footprint = [list(point) for point in coverage.footprint]
    patch: dict[str, Any] = {}
    if footprints.get(drone_id) != footprint:
        patch["camera_footprints"] = {**footprints, drone_id: footprint}
    if airborne:
        # 按任务 ENU 中的固定网格重新量化，适配器对齐后各机的覆盖才能合并。
        size = board.get("coverage_cell_size_m", coverage.cell_size_m)
        existing = {tuple(point) for point in board.get("covered_cells", [])}
        new = {
            ((floor(x / size) + 0.5) * size, (floor(y / size) + 0.5) * size)
            for x, y in coverage.ground_points
        } - existing
        if new:
            patch["covered_cells"] = [list(point) for point in sorted(existing | new)]
            patch["coverage_cell_size_m"] = size
        areas = board.get("task_area_polygons", {})
        revision = board.get("task_area_revision")
        same_areas = revision == board.get("visual_coverage_area_revision")
        previous = board.get("visual_coverage_ratio", {}) if same_areas else {}
        if not same_areas or areas and (new or not previous):
            cells = new if same_areas and previous else existing | new
            patch["visual_coverage_ratio"] = _coverage_ratios(areas, cells, size, previous)
            patch["visual_coverage_area_revision"] = revision
    return KBDelta(blackboard_patch=patch) if patch else None


def _coverage_ratios(
    areas: dict[str, list[list[float]]], cells: set[tuple[float, float]], size: float, previous: dict[str, float],
) -> dict[str, float]:
    ratios = {}
    half = size / 2
    for item_id, vertices in areas.items():
        polygon = Polygon(vertices)
        left, bottom, right, top = polygon.bounds
        area = sum(
            polygon.intersection(box(x - half, y - half, x + half, y + half)).area
            for x, y in cells if left - half < x < right + half and bottom - half < y < top + half
        )
        ratios[item_id] = min(1.0, previous.get(item_id, 0.0) + area / polygon.area)
    return ratios
