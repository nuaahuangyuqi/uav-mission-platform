from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from ump.core.models import DiscoveredTarget, DroneState, KBDelta, PartialProgress, PointENU
from ump.interfaces import SkillPlugin


class InspectParams(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    point: PointENU
    hover_sec: float = Field(default=1.0, ge=0)
    speed: float = Field(default=4.0, gt=0)
    target: DiscoveredTarget | None = None
    target_id: str | None = Field(default=None, min_length=1)


class InspectPoint(SkillPlugin):
    skill_name = "INSPECT_POINT"

    def get_param_model(self) -> type[BaseModel]:
        return InspectParams

    def compile_fallback(
        self, params: dict[str, Any], drone_state: DroneState, resume_from: PartialProgress | None = None,
    ) -> list[dict[str, Any]]:
        options = InspectParams.model_validate(params)
        return [
            {"skill_name": "GOTO", "params": {**options.point.model_dump(exclude_none=True), "speed": options.speed}},
            {
                "skill_name": "HOVER", "params": {"duration": options.hover_sec},
                "target": options.target,
                "target_id": options.target_id,
            },
        ]

    def build_progress_delta(
        self, item_id: str | None, completed_steps: int, total_steps: int,
        completed_sub_cmds: list[dict[str, Any]],
    ) -> KBDelta | None:
        if completed_steps != total_steps:
            return None
        target = completed_sub_cmds[-1].get("target")
        target_id = completed_sub_cmds[-1].get("target_id")
        return KBDelta(
            mark_items_completed=[item_id] if item_id is not None else [],
            upsert_targets=[target.model_copy(update={"confirmed": True})] if target is not None else [],
            confirm_target_ids={target_id} if target_id is not None else set(),
        )
