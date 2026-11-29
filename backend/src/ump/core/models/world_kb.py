from typing import Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .geo import NoFlyZone, PointENU


class DroneState(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    drone_id: str
    adapter_type: str
    status: Literal["OFFLINE", "IDLE", "EXECUTING", "HOVERING", "RTL", "FAULT", "MANUAL"]
    pose: PointENU
    home_pose: PointENU | None = None
    battery_pct: float = Field(ge=0.0, le=100.0)
    remaining_payload_kg: float = 0.0
    capabilities: list[str] = Field(default_factory=list)
    payloads: list[str] = Field(default_factory=list)
    active_node_id: str | None = None
    active_cmd_id: str | None = None
    last_heartbeat_ts: float
    manual_standby: bool = False

    @property
    def mission_ready(self) -> bool:
        return self.active_cmd_id is None and (
            self.status == "IDLE" or self.status == "HOVERING" and self.manual_standby
        )


class DiscoveredTarget(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    target_id: str
    label: str
    pose: PointENU
    confidence: float = Field(ge=0.0, le=1.0)
    discovered_by: str
    confirmed: bool = False
    requires_inspection: bool = True
    timestamp: float
    attributes: dict[str, Any] = Field(default_factory=dict)


class PartialProgress(BaseModel):
    item_id: str
    completed_steps: int = Field(ge=0)
    total_steps: int = Field(ge=0)
    completed_waypoints: list[PointENU] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_progress(self) -> Self:
        if self.completed_steps > self.total_steps:
            raise ValueError("completed_steps 不能超过 total_steps")
        return self


class WorldKB(BaseModel):
    model_config = ConfigDict(frozen=True, allow_inf_nan=False)

    timestamp: float
    elapsed_sec: float
    drones: dict[str, DroneState] = Field(default_factory=dict)
    completed_items: set[str] = Field(default_factory=set)
    area_coverage_ratio: dict[str, float] = Field(default_factory=dict)
    area_last_visited_ts: dict[str, float] = Field(default_factory=dict)
    partial_progress: dict[str, PartialProgress] = Field(default_factory=dict)
    targets: dict[str, DiscoveredTarget] = Field(default_factory=dict)
    dynamic_nfz: list[NoFlyZone] = Field(default_factory=list)
    blackboard: dict[str, Any] = Field(default_factory=dict)


class KBDelta(BaseModel):
    """由 WorldStore 原子合并的字段增量。"""

    model_config = ConfigDict(allow_inf_nan=False)

    upsert_targets: list[DiscoveredTarget] = Field(default_factory=list)
    confirm_target_ids: set[str] = Field(default_factory=set)
    mark_items_completed: list[str] = Field(default_factory=list)
    update_coverage: dict[str, float] = Field(default_factory=dict)
    update_last_visited: dict[str, float] = Field(default_factory=dict)
    upsert_partial_progress: dict[str, PartialProgress] = Field(default_factory=dict)
    reset_item_progress: set[str] = Field(default_factory=set)
    add_dynamic_nfz: list[NoFlyZone] = Field(default_factory=list)
    blackboard_patch: dict[str, Any] = Field(default_factory=dict)
