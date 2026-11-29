from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from .geo import FrameConfig, PointENU


class SpatialTaskItem(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    item_id: str
    kind: Literal["point", "corridor", "area", "depot", "dynamic_target"]
    geometry: list[PointENU]
    priority: int = Field(default=1, ge=1, le=10)
    required_payloads: list[str] = Field(default_factory=list)
    time_window: tuple[float, float] | None = None
    dependencies: list[str] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)


class MissionIR(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    mission_id: str
    task_plugin_id: str
    frame: FrameConfig
    items: list[SpatialTaskItem]
    assigned_drone_ids: list[str]
    is_continuous: bool = False
    objective_weights: dict[str, float] = Field(
        default_factory=lambda: {"makespan": 1.0, "energy": 0.2}
    )
    custom_params: dict[str, Any] = Field(default_factory=dict)
