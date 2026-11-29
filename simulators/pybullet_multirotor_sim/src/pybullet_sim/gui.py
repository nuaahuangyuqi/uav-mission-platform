from logging import getLogger
from math import dist

import pybullet as p

from .flight import Fleet

LOGGER = getLogger(__name__)
FOLLOW_DISTANCE = 5.0
FOLLOW_YAW = 35.0
FOLLOW_PITCH = -28.0


class GuiControls:
    def __init__(self) -> None:
        self.drone_id: str | None = None
        self.overview = False
        self._env = None

    def step(self, fleet: Fleet) -> None:
        client = fleet.client
        if client is None:
            self._env = None
            return
        keys = p.getKeyboardEvents(physicsClientId=client)
        if keys.get(p.B3G_CONTROL, 0) & p.KEY_IS_DOWN:
            return
        rebuild = fleet.env is not self._env
        self._env = fleet.env
        pressed = {key for key, state in keys.items() if state & p.KEY_WAS_TRIGGERED}
        was_overview = self.overview
        if ord("0") in pressed:
            self.overview = True
        for index, drone_id in enumerate(tuple(fleet.drones)[:9], start=1):
            if ord("0") + index in pressed:
                self.drone_id = drone_id
                self.overview = False
                break
        if self.drone_id not in fleet.drones:
            self.drone_id = next(iter(fleet.drones), None)

        if self.overview:
            if rebuild or not was_overview:
                left, bottom, right, top = fleet.fence.bounds
                center = ((left + right) / 2, (bottom + top) / 2, 0)
                distance = max(2.0, max(right - left, top - bottom) * 0.92)
                p.resetDebugVisualizerCamera(distance, 35, -48, center, physicsClientId=client)
            return
        if self.drone_id is None:
            return
        drone = fleet.drones[self.drone_id]
        focus = tuple(map(float, drone.observation[:3]))
        if rebuild or was_overview:
            p.resetDebugVisualizerCamera(FOLLOW_DISTANCE, FOLLOW_YAW, FOLLOW_PITCH, focus, physicsClientId=client)
        else:
            # 读取原生窗口的角度与缩放，只替换跟随中心，保留鼠标操作后的视角。
            yaw, pitch, distance, target = p.getDebugVisualizerCamera(physicsClientId=client)[8:]
            if dist(focus, target) > 0.01:
                p.resetDebugVisualizerCamera(distance, yaw, pitch, focus, physicsClientId=client)

        if pressed & {ord("u"), ord("U")}:
            try:
                command = fleet.unload_at_hover(drone.drone_id)
            except ValueError as exc:
                LOGGER.warning("%s 卸货请求未执行：%s", drone.drone_id, exc)
                return
            if command["status"] == "FAILED":
                LOGGER.warning("%s 卸货请求失败：%s", drone.drone_id, command["error"])
            else:
                LOGGER.info("%s 开始手动卸货，指令 %s", drone.drone_id, command["cmd_id"])
