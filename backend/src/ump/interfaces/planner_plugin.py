from abc import ABC, abstractmethod

from pydantic import BaseModel

from ump.core.models import GraphPatch, MissionIR, PlanGraph, SystemEvent, WorldKB


class PlannerPlugin(ABC):
    @abstractmethod
    def get_config_model(self) -> type[BaseModel]: ...

    @abstractmethod
    def plan(self, mission: MissionIR, kb: WorldKB, config: BaseModel) -> PlanGraph: ...

    @abstractmethod
    def replan(
        self,
        mission: MissionIR,
        kb: WorldKB,
        event: SystemEvent,
        active_graph: PlanGraph,
        config: BaseModel,
    ) -> GraphPatch | None: ...
