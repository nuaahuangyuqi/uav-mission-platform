import asyncio
import math
from abc import ABC, abstractmethod
from time import monotonic


class ClockProvider(ABC):
    @abstractmethod
    def now(self) -> float: ...

    @abstractmethod
    def time_scale(self) -> float: ...

    async def sleep(self, logical_sec: float) -> None:
        # 逻辑时间以倍速推进，协程只需等待对应的真实时长。
        await asyncio.sleep(logical_sec / self.time_scale())


class MonotonicClock(ClockProvider):
    def now(self) -> float:
        return monotonic()

    def time_scale(self) -> float:
        return 1.0


class SimClock(ClockProvider):
    def __init__(self, scale: float = 1.0, *, extrapolate: bool = False) -> None:
        self._sim_time = 0.0
        self._scale = 1.0
        self._anchor: float | None = None
        self._extrapolate = extrapolate
        self.update(0.0, scale)
        self._anchor = None

    def update(self, sim_time: float, scale: float = 1.0) -> None:
        if not math.isfinite(sim_time) or not math.isfinite(scale) or scale <= 0:
            raise ValueError("仿真时间须为有限数，倍率须为正有限数")
        received_at = monotonic()
        # 遥测到达时先按旧倍率推进，延迟帧和重连帧都不能使逻辑时间倒退。
        self._sim_time = max(self._at(received_at), sim_time)
        self._anchor = received_at if self._extrapolate else None
        self._scale = scale

    def _at(self, instant: float) -> float:
        if self._anchor is None:
            return self._sim_time
        return self._sim_time + (instant - self._anchor) * self._scale

    def now(self) -> float:
        return self._at(monotonic()) if self._extrapolate else self._sim_time

    def time_scale(self) -> float:
        return self._scale
