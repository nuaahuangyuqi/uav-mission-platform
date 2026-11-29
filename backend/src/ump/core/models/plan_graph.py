from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

NodeStatus = Literal["PENDING", "READY", "RUNNING", "SUCCEEDED", "FAILED", "PREEMPTED", "SKIPPED"]


class PlanNode(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    node_id: str
    drone_id: str | None = None
    node_type: Literal["SKILL", "SYNC_BARRIER"] = "SKILL"
    skill_name: str | None = None
    skill_params: dict[str, Any] = Field(default_factory=dict)
    item_id: str | None = None
    depends_on: list[str] = Field(default_factory=list)
    loop_target_node_id: str | None = None
    repeat_in_loop: bool = True
    status: NodeStatus = "PENDING"
    progress: float = Field(default=0.0, ge=0.0, le=1.0)


class PlanGraph(BaseModel):
    plan_id: str
    version: int = 1
    nodes: dict[str, PlanNode] = Field(default_factory=dict)


class GraphPatch(BaseModel):
    base_version: int
    cancel_drone_ids: list[str] = Field(default_factory=list)
    remove_node_ids: list[str] = Field(default_factory=list)
    upsert_nodes: list[PlanNode] = Field(default_factory=list)
    loop_target_updates: dict[str, str | None] = Field(default_factory=dict)
