from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

EventType = Literal[
    "TARGET_DETECTED", "TARGET_CONFIRMED", "NEW_TASK_ITEM", "LOW_BATTERY",
    "DRONE_OFFLINE", "MANUAL_TAKEOVER", "NODE_SUCCEEDED", "NODE_FAILED",
    "OPERATOR_INJECT", "EMERGENCY_STOP", "PATCH_REJECTED", "GOAL_ACHIEVED",
]


class SystemEvent(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    event_id: str
    event_type: EventType
    source: str
    timestamp: float
    severity: Literal["INFO", "WARN", "CRITICAL"] = "INFO"
    trigger_replan: bool = False
    payload: dict[str, Any] = Field(default_factory=dict)
    dedup_key: str | None = None
