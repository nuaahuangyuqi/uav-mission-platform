from typing import Any
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

from ump.core.models import KBDelta, SystemEvent, WorldKB
from ump.interfaces import MonitorPlugin


class CoverageGapMonitorConfig(BaseModel):
    model_config = ConfigDict(title="覆盖盲区闭环监控参数", allow_inf_nan=False)

    coverage_gap_threshold: float = Field(
        default=0.94, ge=0.0, le=1.0, title="目标视觉覆盖率阈值",
        description="搜索分区或补看完成后，若真实视觉覆盖率低于该值则触发一次盲区补看事件。",
    )
    max_coverage_gap_rounds: int = Field(
        default=2, ge=0, le=5, title="最大盲区补看轮次",
        description="单个搜索区允许触发运行期盲区补看的最大轮次，避免不可达死角无限循环。",
    )


class CoverageGapMonitor(MonitorPlugin):
    def get_config_model(self) -> type[BaseModel]:
        return CoverageGapMonitorConfig

    async def on_world_tick(self, kb: WorldKB, config: BaseModel) -> tuple[KBDelta | None, list[SystemEvent]]:
        options = CoverageGapMonitorConfig.model_validate(config.model_dump())
        if options.coverage_gap_threshold <= 0 or options.max_coverage_gap_rounds <= 0:
            return None, []
        areas = kb.blackboard.get("task_area_polygons", {})
        ratios = kb.blackboard.get("visual_coverage_ratio", {})
        expected_by_area = kb.blackboard.get("task_area_expected_parts", {})
        camera_drones = [drone for drone in kb.drones.values() if "rgbd_camera" in drone.payloads]
        search_drones = sum("cargo_dropper" not in drone.payloads for drone in camera_drones)
        default_parts = search_drones or len(camera_drones) or 1
        patch: dict[str, Any] = {}
        events: list[SystemEvent] = []
        for area_id in areas:
            part_done = sum(item_id.startswith(f"{area_id}__part_") for item_id in kb.completed_items)
            whole_done = area_id in kb.completed_items
            # 先等原区或全部分区扫完，其他无人机正在扫描的区域不能算作盲区。
            if not whole_done and part_done < expected_by_area.get(area_id, default_parts):
                continue
            completed_count = whole_done + part_done + sum(
                item_id.startswith(f"relook:{area_id}:") for item_id in kb.completed_items
            )
            marker = f"coverage_gap_monitor.state.{area_id}"
            state = kb.blackboard.get(marker) or {"rounds": 0, "completed_count": 0}
            rounds = int(state.get("rounds", 0))
            prev_count = int(state.get("completed_count", 0))
            ratio = float(ratios.get(area_id, 0.0)) if isinstance(ratios, dict) else 0.0
            # 仅在新一轮搜索分区或补看节点刚完成且覆盖仍未达标时边沿触发，防止每 tick 刷屏。
            if (
                completed_count > prev_count
                and rounds < options.max_coverage_gap_rounds
                and ratio < options.coverage_gap_threshold
            ):
                next_round = rounds + 1
                patch[marker] = {"rounds": next_round, "completed_count": completed_count}
                events.append(SystemEvent(
                    event_id=uuid4().hex, event_type="OPERATOR_INJECT",
                    source=f"coverage_gap:{area_id}:{next_round}",
                    timestamp=kb.timestamp, trigger_replan=True,
                    payload={
                        "kind": "coverage_gap", "area_id": area_id,
                        "round": next_round, "coverage_ratio": ratio,
                    },
                ))
            elif completed_count > prev_count and ratio >= options.coverage_gap_threshold:
                patch[marker] = {"rounds": rounds, "completed_count": completed_count}
        return (KBDelta(blackboard_patch=patch) if patch else None), events

    async def on_payload_packet(
        self, drone_id: str, packet: dict[str, Any], kb: WorldKB, config: BaseModel,
    ) -> tuple[KBDelta | None, list[SystemEvent]]:
        return None, []
