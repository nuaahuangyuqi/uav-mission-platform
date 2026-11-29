from copy import deepcopy
from typing import Any

import httpx
from pydantic import BaseModel, ConfigDict

from ump.core.models import GraphPatch, MissionIR, PlanGraph, SystemEvent, WorldKB
from ump.interfaces import PlannerPlugin


class HttpPlannerProxy(PlannerPlugin):
    def __init__(self, endpoint: str, timeout_sec: float) -> None:
        self.endpoint = endpoint
        self.timeout_sec = timeout_sec
        schema = self._request("GET", "/schema").json()
        if not isinstance(schema, dict):
            raise ValueError("远程规划器 /schema 须返回 JSON 对象")

        class RemoteConfig(BaseModel):
            model_config = ConfigDict(extra="allow")

            @classmethod
            def model_json_schema(cls, *args: Any, **kwargs: Any) -> dict[str, Any]:
                # 保留远端定义的字段、默认值与引用，配置校验由规划服务负责。
                return deepcopy(schema)

        self._config_model = RemoteConfig

    def _request(
        self, method: str, path: str, payload: dict[str, Any] | None = None,
    ) -> httpx.Response:
        with httpx.Client(base_url=self.endpoint, timeout=self.timeout_sec, trust_env=False) as client:
            return client.request(method, path, json=payload).raise_for_status()

    def get_config_model(self) -> type[BaseModel]:
        return self._config_model

    def plan(self, mission: MissionIR, kb: WorldKB, config: BaseModel) -> PlanGraph:
        response = self._request("POST", "/plan", {
            "mission": mission.model_dump(mode="json"), "kb": kb.model_dump(mode="json"),
            "config": config.model_dump(mode="json"),
        })
        return PlanGraph.model_validate(response.json())

    def replan(
        self, mission: MissionIR, kb: WorldKB, event: SystemEvent, active_graph: PlanGraph, config: BaseModel,
    ) -> GraphPatch | None:
        response = self._request("POST", "/replan", {
            "mission": mission.model_dump(mode="json"), "kb": kb.model_dump(mode="json"),
            "event": event.model_dump(mode="json"), "active_graph": active_graph.model_dump(mode="json"),
            "config": config.model_dump(mode="json"),
        })
        if response.status_code == 204 or (patch := response.json()) is None:
            return None
        return GraphPatch.model_validate(patch)
