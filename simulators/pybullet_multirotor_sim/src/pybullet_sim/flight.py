import logging
from collections import OrderedDict, deque
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from math import atan2, cos, dist, sin, sqrt
from typing import Any, Literal
from uuid import uuid4

import numpy as np
import pybullet as p
from gym_pybullet_drones.control.DSLPIDControl import DSLPIDControl
from gym_pybullet_drones.envs.CtrlAviary import CtrlAviary
from gym_pybullet_drones.utils.enums import DroneModel, Physics
from numpy.typing import NDArray
from shapely import intersects_xy
from shapely.geometry import LineString, Point, Polygon
from shapely.ops import unary_union

from .cargo import BOX_HALF_EXTENTS, GROUND_BOX_HEIGHT, MAX_FALL_SECONDS, Cargo
from .scene import XYZ, Scene, build_scene
from .wire import (
    CACHE_LIMIT, CARGO_DROPPER, DROP_PAYLOAD, SKILLS, Command, DroneConfiguration, DropPayload,
    FleetDroneConfiguration, Goto, GroundPose, Hover, ManualControl, Params, ReturnHome, Status, StopMode, Takeoff,
)

logger = logging.getLogger(__name__)
PHYSICS_HZ = 240
CONTROL_HZ = 48
DT = 1 / CONTROL_HZ
RADIUS = 0.16
GROUND_TOLERANCE = 0.005
LANDING_CUTOFF = 0.035
GROUND_TRANSFER_ALTITUDE = 0.4
POSITION_TOLERANCE = 0.10
MAX_SPEED = 3.5
MAX_CLIMB_SPEED = 2.2
MAX_DESCENT_SPEED = 1.6
REFERENCE_ACCELERATION = 3.0
DEADMAN_SEC = 0.6


def angle(yaw: float) -> float:
    return atan2(sin(yaw), cos(yaw))


def parse_drone_payloads(ids: Sequence[str], value: object) -> dict[str, list[str]]:
    if not isinstance(value, Mapping):
        raise ValueError("无人机载荷配置须为 ID 到载荷列表的映射")
    parsed = {}
    for drone_id, payloads in value.items():
        if drone_id not in ids:
            raise ValueError(f"载荷配置包含未知无人机 ID：{drone_id}")
        if (not isinstance(payloads, Sequence) or isinstance(payloads, (str, bytes, bytearray))
                or any(not isinstance(payload, str) for payload in payloads)):
            raise ValueError(f"无人机 {drone_id} 的载荷须为字符串列表")
        parsed[drone_id] = list(payloads)
    return parsed


def parse_initial_positions(ids: Sequence[str], value: object) -> dict[str, GroundPose]:
    if not isinstance(value, Mapping):
        raise ValueError("初位配置须为无人机 ID 到 [x, y, z] 的映射")
    poses = {}
    for drone_id, coordinates in value.items():
        if drone_id not in ids:
            raise ValueError(f"初位配置包含未知无人机 ID：{drone_id}")
        if not isinstance(coordinates, (list, tuple)) or len(coordinates) != 3:
            raise ValueError(f"无人机 {drone_id} 的初位须为 [x, y, z]")
        x, y, z = coordinates
        poses[drone_id] = GroundPose(x=x, y=y, z=z)
    return poses


class BusyDrone(ValueError):
    pass


class SceneAviary(CtrlAviary):
    def _housekeeping(self) -> None:
        # 此时 GUI 已连接，URDF 和场景可在关闭重绘的状态下一次加载。
        if self.GUI:
            p.configureDebugVisualizer(p.COV_ENABLE_RENDERING, 0, physicsClientId=self.getPyBulletClient())
        super()._housekeeping()

    def _updateAndStoreKinematicInformation(self) -> None:
        try:
            super()._updateAndStoreKinematicInformation()
        except p.error as first_error:
            context = f"client={self.CLIENT} body_ids={self.DRONE_IDS.tolist()}"
            if not p.isConnected(self.CLIENT):
                first_error.add_note(context)
                raise
            # 物理步可能已经推进。只重读位姿和速度，不能重跑整个 step。
            try:
                super()._updateAndStoreKinematicInformation()
            except p.error as retry_error:
                retry_error.add_note(context)
                raise
            logger.warning("PyBullet 机体状态重读成功 %s error=%s", context, first_error)


@dataclass
class Motion:
    command: Command
    skill: str
    yaw: float
    waypoints: deque[XYZ] = field(default_factory=deque)
    speed: float = 3.0
    duration: float | None = None
    elapsed: float = 0.0
    length: float = 0.0
    segment_start: NDArray[np.float64] | None = None
    distance: float = 0.0
    reference_speed: float = 0.0
    motors_off: bool = False
    payload_name: str | None = None


@dataclass
class Drone:
    drone_id: str
    home: XYZ
    position: XYZ
    hold: XYZ
    controller: DSLPIDControl
    body: int = -1
    observation: NDArray[np.float64] = field(default_factory=lambda: np.zeros(20))
    yaw: float = 0.0
    home_yaw: float = 0.0
    hold_yaw: float = 0.0
    payloads: list[str] = field(default_factory=lambda: ["rgbd_camera"])
    battery_pct: float = 100.0
    motion: Motion | None = None
    manual: ManualControl | None = None
    manual_until: float = 0.0
    manual_landing: bool = False
    touchdown_sec: float = 0.0
    terminal: OrderedDict[str, Command] = field(default_factory=OrderedDict)
    configured_tick: int = 0
    recovery_body: int | None = None
    cargo: Cargo | None = None

    @property
    def resting_status(self) -> Literal["HOVERING", "IDLE"]:
        return "HOVERING" if self.position[2] > 0 else "IDLE"

    def pose(self) -> dict[str, float]:
        x, y, z = self.position
        return {"x": x, "y": y, "z": z, "yaw": self.yaw}

    def state(self) -> dict[str, Any]:
        motion = self.motion
        return {
            "drone_id": self.drone_id,
            "status": ("RTL" if motion.skill == "RTL" else "EXECUTING") if motion else (
                "MANUAL" if self.manual is not None and self.position[2] > 0.05 else self.resting_status
            ),
            "pose": self.pose(),
            "home_pose": {"x": self.home[0], "y": self.home[1], "z": self.home[2], "yaw": self.home_yaw},
            "battery_pct": self.battery_pct,
            "active_cmd_id": motion.command.cmd_id if motion else None,
            "cmd_progress": motion.command.progress if motion else 0.0,
            "capabilities": [*SKILLS, DROP_PAYLOAD] if CARGO_DROPPER in self.payloads else list(SKILLS),
            "payloads": list(self.payloads),
        }

    def query(self, cmd_id: str) -> Command | None:
        if self.motion is not None and self.motion.command.cmd_id == cmd_id:
            return self.motion.command
        return self.terminal.get(cmd_id)


class Fleet:
    def __init__(
        self, scene: Scene, ids: list[str], *, model: DroneModel = DroneModel.CF2X,
        gui: bool = False, gui_shadows: bool = False,
        drone_payloads: Mapping[str, Sequence[str]] | None = None,
        initial_positions: Mapping[str, Sequence[float]] | None = None,
    ) -> None:
        if model not in (DroneModel.CF2X, DroneModel.CF2P):
            raise ValueError("机型须为 cf2x 或 cf2p")
        payloads_by_drone = parse_drone_payloads(ids, drone_payloads if drone_payloads is not None else {})
        poses_by_drone = parse_initial_positions(ids, initial_positions if initial_positions is not None else {})
        self.scene = scene
        self.model = model
        self.gui = gui
        self.gui_shadows = gui_shadows
        self.env: CtrlAviary | None = None
        self.ground = -1
        self.ground_offset = 0.0
        self.tick = 0
        self.drones: dict[str, Drone] = {}
        self.event_index = 0
        self.events: deque[tuple[int, dict[str, Any]]] = deque(maxlen=CACHE_LIMIT)
        self.max_alt = scene.frame.max_alt
        self.fence = Polygon(scene.frame.geofence_polygon)
        self.manual_fence = self.fence.buffer(-RADIUS)
        self.drop_zones = {zone.zone_id: Polygon(zone.polygon) for zone in scene.drop_zones}
        # 起飞点为机身和障碍物留出半径，飞行中则由 Bullet 检测真实接触。
        blocked = unary_union([Polygon(obstacle.polygon).buffer(RADIUS) for obstacle in scene.obstacles])
        self.landing_area = self.fence.buffer(-RADIUS).difference(blocked)
        self.configure_fleet([
            FleetDroneConfiguration(
                drone_id=drone_id, payloads=payloads_by_drone.get(drone_id), initial_pose=poses_by_drone.get(drone_id),
            )
            for drone_id in ids
        ])

    @property
    def client(self) -> int | None:
        return self.env.getPyBulletClient() if self.env is not None else None

    @property
    def sim_time(self) -> float:
        return self.tick / CONTROL_HZ

    def close(self) -> None:
        if self.env is not None and p.isConnected(self.env.getPyBulletClient()):
            self.env.close()
        self.env = None

    def states(self) -> list[dict[str, Any]]:
        return [drone.state() for drone in self.drones.values()]

    def _require_drone(self, drone_id: str) -> Drone:
        if drone_id not in self.drones:
            raise KeyError(f"未知无人机 {drone_id}")
        return self.drones[drone_id]

    def configure_drone(self, drone_id: str, config: DroneConfiguration) -> dict[str, Any]:
        spec = FleetDroneConfiguration(drone_id=drone_id, **config.model_dump())
        self.configure_fleet([spec])
        return self.drones[drone_id].state()

    def configure_fleet(
        self, configs: list[FleetDroneConfiguration], *, replace: bool = False,
    ) -> list[dict[str, Any]]:
        requested = {config.drone_id for config in configs}
        if len(requested) != len(configs):
            raise ValueError("批量配置包含重复的无人机 ID")
        homes = {key: drone.home for key, drone in self.drones.items() if not replace or key in requested}
        for config in configs:
            pose = config.initial_pose
            if pose is not None:
                homes[config.drone_id] = (pose.x, pose.y, 0.0)

        for config in configs:
            if config.drone_id in homes:
                continue
            available = self.landing_area.difference(unary_union([
                Point(x, y).buffer(3 * RADIUS) for x, y, _ in homes.values()
            ]))
            if available.is_empty:
                raise ValueError("围栏内无可用起飞点")
            preferred = Point(float(len(homes)), 0)
            point = preferred if available.covers(preferred) else available.representative_point()
            homes[config.drone_id] = (point.x, point.y, 0.0)

        for drone_id, home in homes.items():
            if not self.landing_area.covers(Point(*home[:2])):
                raise ValueError(f"{drone_id} 起飞点越界或与障碍物重叠")
            if any(key != drone_id and dist(home, point) <= 2 * RADIUS for key, point in homes.items()):
                raise ValueError(f"{drone_id} 与其他无人机起飞点重叠")

        rebuild = self.drones.keys() != homes.keys()
        for drone_id in self.drones.keys() - homes.keys():
            self._preempt(self.drones.pop(drone_id))
        for config in configs:
            self._configure(config, homes[config.drone_id])
        if rebuild:
            self._rebuild()
        else:
            for config in configs:
                drone = self.drones[config.drone_id]
                self._write_pose(drone)
                self._spawn_cargo(drone)
        return self.states()

    def _configure(self, config: FleetDroneConfiguration, home: XYZ) -> None:
        drone = self.drones.get(config.drone_id)
        if drone is None:
            drone = self.drones[config.drone_id] = Drone(
                config.drone_id, home, home, home, DSLPIDControl(self.model),
            )
        else:
            self._preempt(drone)
            if drone.cargo is not None:
                assert self.client is not None
                drone.cargo.remove(self.client)
        if config.initial_pose is not None:
            drone.home_yaw = angle(config.initial_pose.yaw or 0.0)
        drone.home = drone.position = drone.hold = home
        drone.yaw = drone.hold_yaw = drone.home_yaw
        drone.battery_pct = config.battery_pct
        if config.payloads is not None:
            drone.payloads = list(config.payloads)
        drone.cargo = (
            Cargo((home[0], home[1], BOX_HALF_EXTENTS[2]))
            if CARGO_DROPPER in drone.payloads else None
        )
        drone.configured_tick = self.tick
        drone.recovery_body = None
        drone.observation[:] = 0
        drone.observation[:3] = (home[0], home[1], self.ground_offset)
        drone.observation[3:7] = p.getQuaternionFromEuler((0, 0, drone.yaw))
        drone.observation[9] = drone.yaw
        self._reset_controller(drone)

    def _rebuild(self) -> None:
        self.close()
        if not self.drones:
            return

        env = self.env = SceneAviary(
            drone_model=self.model, num_drones=len(self.drones), physics=Physics.PYB_GND_DRAG_DW,
            pyb_freq=PHYSICS_HZ, ctrl_freq=CONTROL_HZ, gui=self.gui, obstacles=False,
            user_debug_gui=False, record=False, vision_attributes=False,
        )
        client = env.getPyBulletClient()
        old_offset = self.ground_offset
        self.ground_offset = env.COLLISION_H / 2 - env.COLLISION_Z_OFFSET
        if self.gui:
            p.configureDebugVisualizer(p.COV_ENABLE_GUI, 0, physicsClientId=client)
            p.configureDebugVisualizer(p.COV_ENABLE_SHADOWS, int(self.gui_shadows), physicsClientId=client)
            p.configureDebugVisualizer(p.COV_ENABLE_TINY_RENDERER, 0, physicsClientId=client)
        # 只保留 scene.py 的地面，避免两个共面的碰撞体与渲染表面。
        p.removeBody(env.PLANE_ID, physicsClientId=client)
        self.ground = build_scene(self.scene, client)
        for drone, body in zip(self.drones.values(), env.DRONE_IDS, strict=True):
            drone.body = int(body)
            drone.recovery_body = None
            drone.observation[2] += self.ground_offset - old_offset
            self._write_pose(drone)
            self._reset_controller(drone)
            if self.gui:
                p.changeVisualShape(drone.body, -1, rgbaColor=(0.1, 0.75, 1, 1), physicsClientId=client)
                p.addUserDebugText(
                    drone.drone_id, (0, 0, 0.22), (0.1, 0.8, 1), parentObjectUniqueId=drone.body,
                    physicsClientId=client,
                )
        for drone in self.drones.values():
            self._spawn_cargo(drone)
        if self.gui:
            p.configureDebugVisualizer(p.COV_ENABLE_RENDERING, 1, physicsClientId=client)

    def _write_pose(self, drone: Drone) -> None:
        state = drone.observation
        p.resetBasePositionAndOrientation(drone.body, state[:3], state[3:7], physicsClientId=self.client)
        p.resetBaseVelocity(drone.body, state[10:13], state[13:16], physicsClientId=self.client)

    def _spawn_cargo(self, drone: Drone) -> None:
        if drone.cargo is not None:
            assert self.client is not None
            drone.cargo.spawn(self.client, [aircraft.body for aircraft in self.drones.values()])

    @staticmethod
    def _reset_controller(drone: Drone) -> None:
        drone.controller.reset()
        # 从当前姿态初始化差分项，重配和接管时不会产生角速度尖峰。
        drone.controller.last_rpy = drone.observation[7:10].copy()

    def execute(self, drone_id: str, cmd_id: str, skill: str, params: dict[str, Any]) -> dict[str, Any]:
        drone = self._require_drone(drone_id)
        existing = drone.query(cmd_id)
        if existing is not None:
            return existing.model_dump()
        command = Command(cmd_id=cmd_id)
        try:
            motion = self._build_motion(drone, command, skill, params)
            if drone.motion is not None:
                if drone.motion.skill != "HOVER" or drone.motion.duration is not None:
                    raise BusyDrone("无人机已有运行中指令")
                self._preempt(drone)
        except ValueError as exc:
            self._terminal(drone, command, "FAILED", str(exc))
            return command.model_dump()
        self._release_manual(drone)
        drone.manual_landing = False
        if motion is None:
            self._terminal(drone, command, "SUCCEEDED")
        else:
            if motion.skill == "HOVER" and drone.recovery_body is None:
                self._hold_here(drone)
            elif motion.skill not in {"HOVER", "LAND"}:
                drone.recovery_body = None
            drone.motion = motion
        return command.model_dump()

    def query(self, drone_id: str, cmd_id: str) -> dict[str, Any]:
        command = self._require_drone(drone_id).query(cmd_id)
        if command is None:
            raise KeyError(f"未知指令 {cmd_id}")
        return command.model_dump()

    def unload_at_hover(self, drone_id: str) -> dict[str, Any]:
        drone = self._require_drone(drone_id)
        if drone.cargo is None or drone.cargo.drop_pose is not None:
            raise ValueError("当前没有可卸下的模拟货箱")
        if (drone.motion is not None or drone.resting_status != "HOVERING"
                or np.linalg.norm(drone.observation[10:13]) >= 0.20):
            raise ValueError("请在无人机停止执行指令并悬停后卸货")
        return self.execute(drone_id, f"gui_drop_{uuid4().hex}", DROP_PAYLOAD, {
            "point": drone.pose(), "duration": 0.25,
        })

    def cancel(self, drone_id: str, cmd_id: str) -> dict[str, Any]:
        drone = self._require_drone(drone_id)
        if drone.motion is not None:
            if drone.motion.command.cmd_id != cmd_id:
                raise BusyDrone("取消请求与当前运行指令不符")
            self._preempt(drone)
        terminal = drone.terminal.get(cmd_id)
        return {
            "cancelled": terminal is not None and terminal.status in {"SUCCEEDED", "PREEMPTED"},
            "drone_status": drone.resting_status,
        }

    def emergency_stop(
        self, drone_id: str, mode: StopMode, *, pending_cmd_ids: list[str] | None = None,
    ) -> dict[str, bool]:
        drone = self._require_drone(drone_id)
        self._preempt(drone)
        for cmd_id in pending_cmd_ids or ():
            # 急停先于在途启动包到达时，仍以同一 ID 的终态拒绝后续启动。
            if drone.query(cmd_id) is None:
                self._terminal(drone, Command(cmd_id=cmd_id), "PREEMPTED")
        if mode == "RTL":
            drone.motion = self._build_motion(drone, Command(cmd_id=uuid4().hex), mode, {})
            drone.recovery_body = None
        return {"accepted": True}

    def set_manual_control(self, drone_id: str, control: ManualControl) -> None:
        drone = self._require_drone(drone_id)
        if not control.moving:
            self._release_manual(drone)
            return
        if drone.motion is not None:
            self._preempt(drone)
        if drone.manual is None:
            self._hold_here(drone)
        if control.up_mps >= 0.2:
            drone.manual_landing = False
        drone.manual = control
        drone.manual_until = self.sim_time + DEADMAN_SEC

    def _release_manual(self, drone: Drone) -> None:
        if drone.manual is not None:
            drone.manual = None
            self._hold_here(drone)
        drone.touchdown_sec = 0.0

    def _manual_reference(self, drone: Drone, control: ManualControl) -> None:
        x, y, z = drone.position
        hx, hy, hz = drone.hold
        grounded = z <= 0.05
        if grounded and control.up_mps < 0 and z > 0:
            drone.touchdown_sec += DT
            if drone.touchdown_sec >= DEADMAN_SEC:
                drone.manual_landing = True
                self._release_manual(drone)
                return
        else:
            drone.touchdown_sec = 0.0
        if not grounded:
            c, s = cos(drone.yaw), sin(drone.yaw)
            vx = control.forward_mps * c + control.right_mps * s
            vy = control.forward_mps * s - control.right_mps * c
            dx, dy = hx + vx * DT - x, hy + vy * DT - y
            scale = min(1.0, 0.25 / max(1e-9, dist((0, 0), (dx, dy))))
            nx, ny = x + dx * scale, y + dy * scale
            if (nx, ny) != (x, y) and self.manual_fence.covers(LineString([(x, y), (nx, ny)])):
                hx, hy = nx, ny
            # 摇杆右偏航为顺时针，ENU 偏航角逆时针为正。
            direction = angle(drone.hold_yaw - drone.yaw) - control.yaw_rate_rps * DT
            drone.hold_yaw = angle(drone.yaw + min(0.45, max(-0.45, direction)))
        else:
            hx, hy = x, y
        up = control.up_mps if not grounded or control.up_mps >= 0.2 else 0.0
        if control.up_mps < 0 and z > 0:
            up = control.up_mps
        floor = min(0.025, z)
        hz = min(self.max_alt, z + 0.25, max(floor, z - 0.25, hz + up * DT))
        drone.hold = (hx, hy, hz)

    def step(self) -> list[dict[str, Any]]:
        self.tick += 1
        if self.env is None:
            return []
        actions = np.array([self._control(drone) for drone in self.drones.values()])
        try:
            observations, _, _, _, _ = self.env.step(actions)
        except p.error as exc:
            exc.add_note(f"sim_time={self.sim_time:.3f} drone_bodies={[(key, drone.body) for key, drone in self.drones.items()]}")
            raise
        packets = []
        for drone, state in zip(self.drones.values(), observations, strict=True):
            drone.observation = state
            packet = self._step_cargo(drone, state)
            if packet is not None:
                packets.append(packet)
            self._update(drone, state)
        return packets

    def _step_cargo(self, drone: Drone, state: NDArray[np.float64]) -> dict[str, Any] | None:
        cargo = drone.cargo
        if cargo is None:
            return None
        client = self.client
        assert client is not None
        if cargo.drop_pose is None:
            x, y, z = map(float, state[:3])
            cargo.follow(client, (x, y, z - self.ground_offset), state[10:13], float(state[9]), DT)
            return None
        landing = cargo.fall(client, DT)
        if landing is None:
            return None
        zone_id = next((zone_id for zone_id, polygon in self.drop_zones.items()
                        if landing["z"] <= GROUND_BOX_HEIGHT and intersects_xy(polygon, landing["x"], landing["y"])), None)
        cargo.landing_result = {"landing_pose": landing, "in_drop_zone": zone_id is not None, "zone_id": zone_id}
        return {"drone_id": drone.drone_id, "packet": {
            "type": "cargo_dropped", "pose": landing, "drop_pose": cargo.drop_pose,
            "in_drop_zone": zone_id is not None, "zone_id": zone_id,
        }}

    def _build_motion(self, drone: Drone, command: Command, skill: str, params: dict[str, Any]) -> Motion | None:
        x, y, z = drone.position
        motion = Motion(command, skill, drone.yaw)
        if skill == "TAKEOFF":
            altitude = Takeoff.model_validate(params).altitude
            if altitude > self.max_alt:
                raise ValueError("起飞高度超过场地限高")
            if z > 0 and z >= altitude - 0.3:
                return None
            route = [(x, y, altitude)]
        elif skill in {"GOTO", DROP_PAYLOAD}:
            if skill == DROP_PAYLOAD:
                if CARGO_DROPPER not in drone.payloads:
                    raise ValueError("无人机未挂载 cargo_dropper")
                drop = DropPayload.model_validate(params)
                target = drop.point
                if drone.cargo is not None:
                    if drone.cargo.drop_pose is not None:
                        raise ValueError("本架次货箱已投放")
                    if target.z < self.scene.frame.min_alt or target.z <= 0:
                        raise ValueError("投放高度须满足场地最低飞行高度")
                motion.speed = min(drop.speed, MAX_SPEED)
                motion.duration = drop.duration
                motion.payload_name = drop.payload_name
            else:
                target = Goto.model_validate(params)
                motion.speed = min(target.speed, MAX_SPEED)
            route = [(target.x, target.y, target.z)]
            if target.yaw is not None:
                motion.yaw = angle(target.yaw)
            elif dist((x, y), route[0][:2]) > 1e-6:
                motion.yaw = atan2(target.y - y, target.x - x)
            if target.z == 0 and dist((x, y), route[0][:2]) > POSITION_TOLERANCE:
                height = max(min(z, self.max_alt), min(GROUND_TRANSFER_ALTITUDE, self.max_alt))
                route.insert(0, (target.x, target.y, height))
        elif skill == "HOVER":
            motion.duration = Hover.model_validate(params).duration
            return motion
        elif skill == "RTL":
            home_x, home_y, _ = drone.home
            # 实测高度允许小幅过冲；返航参考仍受场地限高约束。
            requested_height = ReturnHome.model_validate(params).return_altitude or 0.0
            height = max(min(z, self.max_alt), requested_height)
            if z == 0 and dist((x, y), (home_x, home_y)) > POSITION_TOLERANCE:
                height = max(height, min(GROUND_TRANSFER_ALTITUDE, self.max_alt))
            route = []
            if abs(z - height) > POSITION_TOLERANCE:
                route.append((x, y, height))
            if height > 0:
                route.append((home_x, home_y, height))
            route.append(drone.home)
            motion.yaw = drone.home_yaw
        elif skill == "LAND":
            Params.model_validate(params)
            route = []
            if drone.recovery_body is not None and z > 0:
                x, y, escape_z = drone.hold
                if not self.landing_area.covers(Point(x, y)):
                    raise ValueError("碰撞恢复后无安全降落点")
                # 先到碰撞法线给出的安全点，再垂直下降。
                route.append((x, y, min(max(z, escape_z), self.max_alt)))
            route.append((x, y, 0.0))
        else:
            raise ValueError(f"未知技能 {skill}")
        if any(z > self.max_alt or not intersects_xy(self.fence, x, y) for x, y, z in route):
            raise ValueError("目标超出围栏或场地限高")
        motion.waypoints.extend(route)
        motion.length = sum(dist(a, b) for a, b in zip([drone.position, *route], route))
        return motion

    def _reference(self, drone: Drone) -> tuple[NDArray[np.float64], NDArray[np.float64], float]:
        motion = drone.motion
        if motion is None or not motion.waypoints:
            target = np.array(drone.hold)
            target[2] += self.ground_offset
            return target, np.zeros(3), drone.hold_yaw
        if motion.segment_start is None:
            motion.segment_start = drone.observation[:3].copy()
        target = np.array(motion.waypoints[0])
        # 落地以物理接触为准。参考高度略低于接地点，克服近地效应。
        target[2] += self.ground_offset if target[2] > 0 else self.ground_offset - 0.025
        segment = target - motion.segment_start
        length = float(np.linalg.norm(segment))
        if length < 1e-9:
            return target, np.zeros(3), motion.yaw
        direction = segment / length
        vertical_limit = MAX_CLIMB_SPEED if direction[2] >= 0 else MAX_DESCENT_SPEED
        remaining = max(0.0, length - motion.distance)
        speed = min(
            motion.speed, vertical_limit / max(abs(direction[2]), 1e-9),
            sqrt(2 * REFERENCE_ACCELERATION * remaining), 3 * remaining,
        )
        motion.reference_speed += float(np.clip(
            speed - motion.reference_speed, -REFERENCE_ACCELERATION * DT, REFERENCE_ACCELERATION * DT,
        ))
        motion.distance = min(length, motion.distance + motion.reference_speed * DT)
        return motion.segment_start + motion.distance * direction, motion.reference_speed * direction, motion.yaw

    def _control(self, drone: Drone) -> NDArray[np.float64]:
        if drone.manual is not None:
            if self.sim_time >= drone.manual_until:
                self._release_manual(drone)
            else:
                self._manual_reference(drone, drone.manual)
        if drone.manual_landing:
            return np.zeros(4)
        motion = drone.motion
        if motion is None or not motion.waypoints:
            if drone.resting_status == "IDLE" and (drone.manual is None or drone.manual.up_mps < 0.2):
                return np.zeros(4)
        elif motion.waypoints[0][2] == 0:
            # 贴地时近地效应会让最低转速仍有升力，切桨后由 Bullet 完成触地。
            horizontal_error = dist(drone.position[:2], motion.waypoints[0][:2])
            if drone.position[2] <= LANDING_CUTOFF and horizontal_error <= POSITION_TOLERANCE:
                motion.motors_off = True
            if motion.motors_off:
                return np.zeros(4)
        target_pos, target_vel, yaw = self._reference(drone)
        if motion is not None and motion.skill == "RTL":
            # 姿态控制器在相差恰好 π 时旋转误差趋近于零，分段给偏航参考，平移可同时开始。
            yaw = drone.yaw + float(np.clip(angle(yaw - drone.yaw), -1.0, 1.0))
        state = drone.observation
        position_error = target_pos - state[:3]
        velocity_error = target_vel - state[10:13]
        # 即使急停时还有惯性，也把内环的误差限制在小倾角、正推力可跟踪的范围。
        for error, horizontal, down, up in (
            (position_error, 0.18, -0.09, 0.22), (velocity_error, 0.40, -0.18, 0.35),
        ):
            error[:2] *= min(1.0, horizontal / max(float(np.linalg.norm(error[:2])), 1e-9))
            error[2] = np.clip(error[2], down, up)
        controller = drone.controller
        controller.last_rpy[2] = state[9] - angle(state[9] - controller.last_rpy[2])
        rpm, _, _ = controller.computeControlFromState(
            DT, state, state[:3] + position_error, target_rpy=np.array((0, 0, yaw)),
            target_vel=state[10:13] + velocity_error,
        )
        return rpm

    def _update(self, drone: Drone, state: NDArray[np.float64]) -> None:
        previous_position = drone.position
        x, y, center_z = map(float, state[:3])
        z = center_z - self.ground_offset
        drone.position = (x, y, z if z > GROUND_TOLERANCE else 0.0)
        drone.yaw = float(state[9])
        if drone.position[2] > 0:
            drone.battery_pct = max(0.0, drone.battery_pct - 0.08 * DT)
        motion = drone.motion
        if motion is None and drone.recovery_body is None and drone.manual is None and not drone.manual_landing:
            return
        contacts = p.getContactPoints(bodyA=drone.body, physicsClientId=self.client) or ()
        cargo_bodies = {aircraft.cargo.body for aircraft in self.drones.values() if aircraft.cargo is not None}
        obstacle_contacts = [hit for hit in contacts if hit[2] != self.ground and hit[2] not in cargo_bodies and hit[8] <= 0]
        departing = motion is not None and motion.skill == "LAND" and len(motion.waypoints) > 1
        recovering = motion is not None and (motion.skill == "HOVER" or departing)
        # 接触可能先于安全间距消失。仅在悬停或离墙段容许与同一个障碍延续接触。
        separated = (
            (drone.recovery_body is not None or departing)
            and not obstacle_contacts and self.landing_area.covers(Point(x, y))
        )
        if separated:
            drone.recovery_body = None
        if drone.manual_landing and drone.resting_status == "IDLE" and any(hit[2] == self.ground for hit in contacts):
            drone.manual_landing = False
            self._hold_here(drone)
        if drone.manual is not None and (obstacle_contacts or not self.fence.covers(Point(x, y)) or z > self.max_alt + 0.05):
            self._release_manual(drone)
            if obstacle_contacts:
                hit = obstacle_contacts[0]
                nx, ny, nz = hit[7]
                drone.hold = (x + 0.20 * nx, y + 0.20 * ny, min(self.max_alt, max(0.0, z + 0.20 * nz)))
                drone.recovery_body = hit[2]
            else:
                px, py, pz = previous_position
                drone.hold = (px, py, min(self.max_alt, pz))
            self._reset_controller(drone)
        if motion is None:
            return
        contact = next((hit for hit in obstacle_contacts if not recovering or hit[2] != drone.recovery_body), None)
        if contact is not None or not intersects_xy(self.fence, x, y):
            self._hold_here(drone)
            if contact is not None:
                # 用接触法线将悬停参考移出障碍，机身位置和速度仍由 Bullet 积分。
                nx, ny, nz = contact[7]
                drone.hold = (x + 0.20 * nx, y + 0.20 * ny, max(0.0, z + 0.20 * nz))
                drone.recovery_body = contact[2]
            else:
                drone.hold = previous_position
                drone.recovery_body = None
            self._finish_motion(drone, "FAILED", "碰撞" if contact is not None else "飞出围栏")
            return
        if motion.skill == "HOVER":
            motion.elapsed += DT
            if motion.duration is not None:
                if motion.elapsed >= motion.duration:
                    self._finish_motion(drone, "SUCCEEDED")
                else:
                    motion.command.progress = motion.elapsed / motion.duration
            return
        if motion.skill == DROP_PAYLOAD and not motion.waypoints:
            motion.elapsed += DT
            self._hold_for_drop(drone, motion)
            return
        target = motion.waypoints[0]
        near = dist(drone.position, target) <= POSITION_TOLERANCE
        slow = float(np.linalg.norm(state[10:13])) < 0.20
        aligned = abs(angle(motion.yaw - drone.yaw)) < 0.10 and abs(state[15]) < 0.35
        if target[2] == 0:
            # 触地停桨后无需继续转动偏航。RTL 已在进近段对正返航航向。
            arrived = near and slow and drone.resting_status == "IDLE" and any(
                hit[2] == self.ground for hit in contacts
            )
        else:
            # RTL 的升高段只等位置和速度稳定，进近点仍在下降前校准返航航向。
            arrived = near and slow and (aligned or (motion.skill == "RTL" and len(motion.waypoints) > 2))
        if arrived and (not departing or separated):
            motion.waypoints.popleft()
            if not motion.waypoints:
                drone.hold = target
                drone.hold_yaw = motion.yaw
                if motion.skill == DROP_PAYLOAD:
                    self._hold_for_drop(drone, motion)
                else:
                    self._finish_motion(drone, "SUCCEEDED")
                return
            motion.segment_start = None
            motion.distance = motion.reference_speed = 0.0
            motion.motors_off = False
        if motion.length > 0:
            route = [drone.position, *motion.waypoints]
            remaining = sum(dist(a, b) for a, b in zip(route, route[1:]))
            progress = min(0.999, 1 - remaining / motion.length)
            motion.command.progress = max(motion.command.progress, progress * (0.5 if motion.skill == DROP_PAYLOAD else 1.0))

    def _hold_for_drop(self, drone: Drone, motion: Motion) -> None:
        assert motion.duration is not None
        cargo = drone.cargo
        if motion.elapsed < motion.duration:
            hold_share = 0.25 if cargo is not None else 0.5
            motion.command.progress = 0.5 + hold_share * motion.elapsed / motion.duration
            return
        if cargo is None:
            pose = drone.pose()
            motion.command.result = {"dropped": True, "payload_name": motion.payload_name, "drop_pose": pose,
                                     "landing_pose": {**pose, "z": 0.0}}
            self._finish_motion(drone, "SUCCEEDED")
            return
        if cargo.drop_pose is None:
            assert self.client is not None
            cargo.release(self.client, drone.pose(), [aircraft.body for aircraft in self.drones.values()])
            motion.command.result.update(dropped=True, payload_name=motion.payload_name, drop_pose=cargo.drop_pose)
        if cargo.landing_result is not None:
            motion.command.result.update(cargo.landing_result)
            self._finish_motion(drone, "SUCCEEDED")
        else:
            motion.command.progress = 0.75 + 0.25 * min(0.999, cargo.elapsed / MAX_FALL_SECONDS)

    @staticmethod
    def _hold_here(drone: Drone) -> None:
        drone.hold = drone.position
        drone.hold_yaw = drone.yaw

    def _preempt(self, drone: Drone) -> None:
        self._release_manual(drone)
        drone.manual_landing = False
        if drone.recovery_body is None:
            self._hold_here(drone)
        if drone.motion is not None and drone.motion.skill == DROP_PAYLOAD:
            # 投放取消须在回执前刹停，之后由原有物理控制器接管悬停。
            zero = (0.0, 0.0, 0.0)
            p.resetBaseVelocity(drone.body, zero, zero, physicsClientId=self.client)
            drone.observation[10:16] = 0.0
        self._reset_controller(drone)
        self._finish_motion(drone, "PREEMPTED")

    def _finish_motion(self, drone: Drone, status: Status, error: str | None = None) -> None:
        if drone.motion is not None:
            command = drone.motion.command
            if status in {"FAILED", "PREEMPTED"}:
                log = logger.warning if status == "FAILED" else logger.info
                log("指令终态 drone_id=%s cmd_id=%s skill_name=%s sim_time=%.3f status=%s error=%s",
                    drone.drone_id, command.cmd_id, drone.motion.skill, self.sim_time, status, error)
            drone.motion = None
            self._terminal(drone, command, status, error)

    def _terminal(self, drone: Drone, command: Command, status: Status, error: str | None = None) -> None:
        command.status = status
        command.error = error
        if status == "SUCCEEDED":
            command.progress = 1.0
        command.result = {"pose": drone.pose(), **command.result}
        drone.terminal[command.cmd_id] = command
        if len(drone.terminal) > CACHE_LIMIT:
            drone.terminal.popitem(last=False)
        self.event_index += 1
        self.events.append((self.event_index, {"drone_id": drone.drone_id, **command.model_dump()}))
