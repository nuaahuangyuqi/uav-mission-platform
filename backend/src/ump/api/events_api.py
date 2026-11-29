from typing import Any
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field, ValidationError

from ump.core.models import DiscoveredTarget, KBDelta, PointENU, SpatialTaskItem, SystemEvent

from .missions_api import find_run

router = APIRouter(prefix="/api/missions")


class EventInput(SystemEvent):
    event_id: str = Field(default_factory=lambda: uuid4().hex)
    source: str = "operator"
    timestamp: float = 0.0


class TargetInput(BaseModel):
    target_id: str = Field(default_factory=lambda: uuid4().hex, min_length=1)
    label: str = "人工标记目标"
    point: PointENU


@router.post("/{run_id}/inject_event", status_code=202)
async def inject_event(request: Request, run_id: str, body: EventInput) -> dict[str, Any]:
    platform = request.app.state.platform
    run = find_run(request, run_id)
    if run.task.done() or run.scheduler.state not in {"PLANNING", "EXECUTING", "REPLANNING"}:
        raise HTTPException(409, "任务当前无法接收事件")
    timestamp = body.timestamp or platform.clock.now()
    event = SystemEvent.model_validate(body.model_dump() | {"timestamp": timestamp})
    if event.event_type == "NEW_TASK_ITEM":
        try:
            item = SpatialTaskItem.model_validate(event.payload.get("item", event.payload))
        except ValidationError as exc:
            raise HTTPException(422, exc.errors(include_context=False, include_input=False)) from exc
        event = event.model_copy(update={
            "trigger_replan": True, "dedup_key": event.dedup_key if event.dedup_key is not None else item.item_id,
        })
    if event.event_type == "TARGET_DETECTED":
        try:
            target = TargetInput.model_validate(body.payload)
        except ValidationError as exc:
            raise HTTPException(422, exc.errors(include_context=False, include_input=False)) from exc
        async with platform.lock:
            if run.task.done() or run.scheduler.state not in {"PLANNING", "EXECUTING", "REPLANNING"}:
                raise HTTPException(409, "任务当前无法接收事件")
            if target.target_id in (await platform.world.snapshot()).targets:
                raise HTTPException(409, "目标 ID 已存在")
            # 先提交知识库再发布，让重规划线程从同一快照读到目标。
            await platform.world.apply_delta(KBDelta(upsert_targets=[DiscoveredTarget(
                target_id=target.target_id, label=target.label, pose=target.point, confidence=1.0,
                discovered_by=body.source, timestamp=timestamp,
            )]))
            event = event.model_copy(update={
                "trigger_replan": True, "source": f"{body.source}:{target.target_id}",
                "payload": body.payload | target.model_dump(mode="json"),
            })
            published = await platform.bus.publish(event)
    else:
        published = await platform.bus.publish(event)
    return {"event": event.model_dump(mode="json"), "published": published}
