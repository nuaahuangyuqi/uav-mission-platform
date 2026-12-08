from collections import OrderedDict, deque
from dataclasses import dataclass, field
from math import atan2, cos, dist, sin
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError, field_validator

Position = tuple[float, float, float]
Status = Literal["RUNNING", "SUCCEEDED", "FAILED", "PREEMPTED"]
SKILLS = ("TAKEOFF", "GOTO", "HOVER", "RTL", "LAND")
DROP_PAYLOAD = "DROP_PAYLOAD"
CARGO_DROPPER = "cargo_dropper"
CACHE_LIMIT = 200
VERTICAL_TOLERANCE = 0.3
DEADMAN_SEC = 0.6


class Params(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False, extra="forbid")


class Takeoff(Params):
    altitude: float = Field(gt=0)


class Waypoint(Params):
    x: float
    y: float
    z: float = Field(ge=0)
    yaw: float | None = None


class Goto(Waypoint):
    speed: float = Field(default=4.0, gt=0)


class DropPayload(Params):
    point: Waypoint
    duration: float = Field(default=1.0, ge=0)
    speed: float = Field(default=4.0, gt=0)
    payload_name: str = CARGO_DROPPER


class Hover(Params):
    duration: float | None = Field(default=None, ge=0)


class ReturnHome(Params):
    return_altitude: float | None = Field(default=None, gt=0)


class ManualControl(Params):
    forward_mps: float = Field(0.0, ge=-3.5, le=3.5)
    right_mps: float = Field(0.0, ge=-3.5, le=3.5)
    up_mps: float = Field(0.0, ge=-1.6, le=2.2)
    yaw_rate_rps: float = Field(0.0, ge=-2.0, le=2.0)

    @property
    def moving(self) -> bool:
        return any((self.forward_mps, self.right_mps, self.up_mps, self.yaw_rate_rps))


class GroundPose(Params):
    x: float
    y: float
    z: float = 0.0
    yaw: float | None = None

    @field_validator("z")
    @classmethod
    def require_ground(cls, z: float) -> float:
        if z != 0.0:
            raise ValueError("初始起飞点 z 须为 0")
        return z


class DroneConfiguration(Params):
    initial_pose: GroundPose | None = None
    payloads: list[str] | None = None
    battery_pct: float = Field(default=100.0, ge=0, le=100)


class FleetDroneConfiguration(DroneConfiguration):
    drone_id: str = Field(min_length=1)


class Command(BaseModel):
    cmd_id: str
    status: Status = "RUNNING"
    progress: float = 0.0
    result: dict[str, Any] = Field(default_factory=dict)
    error: str | None = None


@dataclass
class Motion:
    command: Command
    skill: str
    speed: float = 3.0
    waypoints: deque[Position] = field(default_factory=deque)
    duration: float | None = None
    elapsed: float = 0.0
    yaw: float | None = None
    length: float = 0.0
    payload_name: str | None = None


@dataclass
class Drone:
    drone_id: str
    home: Position
    position: Position
    yaw: float = 0.0
    home_yaw: float = 0.0
    payloads: list[str] = field(default_factory=lambda: ["camera"])
    velocity: Position = (0.0, 0.0, 0.0)
    battery_pct: float = 100.0
    motion: Motion | None = None
    manual: ManualControl | None = None
    manual_until: float = 0.0
    touchdown_sec: float = 0.0
    terminal: OrderedDict[str, Command] = field(default_factory=OrderedDict)

    @property
    def resting_status(self) -> Literal["HOVERING", "IDLE"]:
        return "HOVERING" if self.position[2] > 0 else "IDLE"


class Fleet:
    def __init__(
        self, positions: dict[str, Position], time_scale: float, *,
        geofence_bounds: tuple[float, float, float, float] | None = None, max_altitude: float | None = None,
    ) -> None:
        self.drones = {key: Drone(key, point, point) for key, point in positions.items()}
        self.time_scale = time_scale
        self.geofence_bounds = geofence_bounds
        self.max_altitude = max_altitude
        self.sim_time = 0.0
        self.event_index = 0
        self.events: deque[tuple[int, dict[str, Any]]] = deque(maxlen=CACHE_LIMIT)

    def configure_drone(self, drone_id: str, config: DroneConfiguration) -> dict[str, Any]:
        drone = self.drones.get(drone_id)
        pose = config.initial_pose
        home = (pose.x, pose.y, pose.z) if pose is not None else (drone.home if drone else (0.0, 0.0, 0.0))
        yaw = (pose.yaw or 0.0) if pose is not None else (drone.home_yaw if drone else 0.0)
        if drone is None:
            drone = self.drones[drone_id] = Drone(drone_id, home, home)
        self.emergency_stop(drone, "HOVER")
        drone.home = drone.position = home
        drone.home_yaw = drone.yaw = atan2(sin(yaw), cos(yaw))
        drone.battery_pct = config.battery_pct
        if config.payloads is not None:
            drone.payloads = list(config.payloads)
        return self._state(drone)

    def configure_fleet(
        self, drones: list[FleetDroneConfiguration], *, replace: bool = False,
    ) -> list[dict[str, Any]]:
        requested = {config.drone_id for config in drones}
        if len(requested) != len(drones):
            raise ValueError("批量配置包含重复的无人机 ID")
        for config in drones:
            self.configure_drone(config.drone_id, config)
        if replace:
            for drone_id in self.drones.keys() - requested:
                self.emergency_stop(self.drones.pop(drone_id), "HOVER")
        return self.states()

    def states(self) -> list[dict[str, Any]]:
        return [self._state(drone) for drone in self.drones.values()]

    def _state(self, drone: Drone) -> dict[str, Any]:
        motion = drone.motion
        return {
            "drone_id": drone.drone_id,
            "status": ("RTL" if motion.skill == "RTL" else "EXECUTING") if motion else (
                "MANUAL" if drone.manual is not None and drone.position[2] > 0.05 else drone.resting_status
            ),
            "pose": self._pose(drone),
            "battery_pct": drone.battery_pct,
            "active_cmd_id": motion.command.cmd_id if motion else None,
            "cmd_progress": motion.command.progress if motion else 0.0,
            "capabilities": [*SKILLS, DROP_PAYLOAD] if CARGO_DROPPER in drone.payloads else list(SKILLS),
            "payloads": list(drone.payloads),
        }

    @staticmethod
    def _pose(drone: Drone) -> dict[str, float]:
        x, y, z = drone.position
        return {"x": x, "y": y, "z": z, "yaw": drone.yaw}

    def query(self, drone: Drone, cmd_id: str) -> Command | None:
        if drone.motion is not None and drone.motion.command.cmd_id == cmd_id:
            return drone.motion.command
        return drone.terminal.get(cmd_id)

    def execute(self, drone: Drone, cmd_id: str, skill: str, params: dict[str, Any]) -> Command:
        existing = self.query(drone, cmd_id)
        if existing is not None:
            return existing
        command = Command(cmd_id=cmd_id)
        try:
            motion = self._build_motion(drone, command, skill, params)
        except (ValidationError, ValueError) as exc:
            self._terminal(drone, command, "FAILED", str(exc))
            return command
        if drone.motion is not None:
            current = drone.motion
            if current.skill == "HOVER" and current.duration is None:
                self._stop(drone, "PREEMPTED")
            else:
                self._terminal(drone, command, "FAILED", "无人机已有运行中指令")
                return command
        self._release_manual(drone)
        if motion is None:
            self._terminal(drone, command, "SUCCEEDED")
        else:
            drone.motion = motion
        return command

    def cancel(self, drone: Drone, cmd_id: str) -> bool:
        if drone.motion is not None:
            if drone.motion.command.cmd_id != cmd_id:
                return False
            self._stop(drone, "PREEMPTED")
        terminal = drone.terminal.get(cmd_id)
        # 终态恰好先到时，飞机若已静止也可以安全交接。
        return terminal is not None and terminal.status in {"SUCCEEDED", "PREEMPTED"}

    def emergency_stop(
        self, drone: Drone, mode: Literal["HOVER", "RTL"], *, pending_cmd_ids: list[str] | None = None,
    ) -> None:
        self._release_manual(drone)
        if drone.motion is not None:
            self._stop(drone, "PREEMPTED")
        for cmd_id in pending_cmd_ids or ():
            # 急停先于在途启动包到达时，仍以同一 ID 的终态拒绝后续启动。
            if self.query(drone, cmd_id) is None:
                self._terminal(drone, Command(cmd_id=cmd_id), "PREEMPTED")
        drone.velocity = (0.0, 0.0, 0.0)
        if mode == "RTL":
            drone.motion = self._build_motion(drone, Command(cmd_id=uuid4().hex), "RTL", {})

    @staticmethod
    def _release_manual(drone: Drone) -> None:
        if drone.manual is not None:
            drone.manual = None
            drone.velocity = (0.0, 0.0, 0.0)
        drone.touchdown_sec = 0.0

    def set_manual_control(self, drone_id: str, control: ManualControl) -> None:
        drone = self.drones[drone_id]
        if not control.moving:
            self._release_manual(drone)
            return
        if drone.motion is not None:
            self._stop(drone, "PREEMPTED")
        drone.manual = control
        drone.manual_until = self.sim_time + DEADMAN_SEC

    def _advance_manual(self, drone: Drone, control: ManualControl, dt: float) -> None:
        x, y, z = drone.position
        grounded = z <= 0.05
        if grounded and control.up_mps < 0:
            drone.touchdown_sec += dt
            if drone.touchdown_sec >= DEADMAN_SEC - 1e-9:
                drone.position = (x, y, 0.0)
                self._release_manual(drone)
                return
        else:
            drone.touchdown_sec = 0.0
        if grounded:
            vx = vy = 0.0
        else:
            c, s = cos(drone.yaw), sin(drone.yaw)
            vx = control.forward_mps * c + control.right_mps * s
            vy = control.forward_mps * s - control.right_mps * c
            # 摇杆右偏航为顺时针，ENU 偏航角逆时针为正。
            yaw = drone.yaw - control.yaw_rate_rps * dt
            drone.yaw = atan2(sin(yaw), cos(yaw))
        up = control.up_mps if not grounded or control.up_mps >= 0.2 else 0.0
        nx, ny, nz = x + vx * dt, y + vy * dt, max(0.01 if z > 0 else 0.0, z + up * dt)
        if self.geofence_bounds is not None:
            left, bottom, right, top = self.geofence_bounds
            nx, ny = min(right, max(left, nx)), min(top, max(bottom, ny))
        nz = min(self.max_altitude if self.max_altitude is not None else 50.0, nz)
        drone.position = (nx, ny, nz)
        drone.velocity = ((nx - x) / dt, (ny - y) / dt, (nz - z) / dt)

    def step(self, dt: float) -> None:
        previous = self.sim_time
        self.sim_time += dt
        for drone in self.drones.values():
            if drone.motion is not None:
                self._advance(drone, drone.motion, dt)
            elif drone.manual is not None:
                active_dt = min(dt, drone.manual_until - previous)
                if active_dt > 0:
                    self._advance_manual(drone, drone.manual, active_dt)
                if self.sim_time >= drone.manual_until:
                    self._release_manual(drone)
            if drone.position[2] > 0:
                drone.battery_pct = max(0.0, drone.battery_pct - 0.08 * dt)

    def _terminal(
        self, drone: Drone, command: Command, status: Status, error: str | None = None,
    ) -> None:
        command.status = status
        command.error = error
        if status == "SUCCEEDED":
            command.progress = 1.0
        command.result = {"pose": self._pose(drone), **command.result}
        drone.terminal[command.cmd_id] = command
        if len(drone.terminal) > CACHE_LIMIT:
            drone.terminal.popitem(last=False)
        self.event_index += 1
        self.events.append((self.event_index, {"drone_id": drone.drone_id, **command.model_dump()}))

    def _stop(self, drone: Drone, status: Status) -> None:
        assert drone.motion is not None
        command = drone.motion.command
        drone.motion = None
        drone.velocity = (0.0, 0.0, 0.0)
        self._terminal(drone, command, status)

    def _build_motion(
        self, drone: Drone, command: Command, skill: str, params: dict[str, Any],
    ) -> Motion | None:
        x, y, z = drone.position
        route: list[Position]
        motion = Motion(command, skill)
        if skill == "TAKEOFF":
            altitude = Takeoff.model_validate(params).altitude
            if z > 0 and z >= altitude - VERTICAL_TOLERANCE:
                return None
            route = [(x, y, altitude)]
        elif skill in {"GOTO", DROP_PAYLOAD}:
            if skill == DROP_PAYLOAD:
                if CARGO_DROPPER not in drone.payloads:
                    raise ValueError("无人机未挂载 cargo_dropper")
                drop = DropPayload.model_validate(params)
                target = drop.point
                motion.speed = drop.speed
                motion.duration = drop.duration
                motion.payload_name = drop.payload_name
            else:
                target = Goto.model_validate(params)
                motion.speed = target.speed
            motion.yaw = target.yaw
            route = [(target.x, target.y, target.z)]
            if self.geofence_bounds is not None:
                left, bottom, right, top = self.geofence_bounds
                if not (left <= target.x <= right and bottom <= target.y <= top):
                    raise ValueError("目标超出围栏")
            if self.max_altitude is not None and target.z > self.max_altitude:
                raise ValueError("目标超出场地限高")
        elif skill == "HOVER":
            motion.duration = Hover.model_validate(params).duration
            return motion
        elif skill == "RTL":
            height = max(z, ReturnHome.model_validate(params).return_altitude or z)
            home_x, home_y, home_z = drone.home
            motion.yaw = drone.home_yaw
            route = [(x, y, height), (home_x, home_y, height), (home_x, home_y, home_z)]
        elif skill == "LAND":
            Params.model_validate(params)
            route = [(x, y, 0.0)]
        else:
            raise ValueError(f"未知技能 {skill}")
        motion.waypoints.extend(route)
        motion.length = sum(dist(left, right) for left, right in zip([drone.position, *route], route))
        return motion

    def _hold_for_drop(self, drone: Drone, motion: Motion, dt: float) -> None:
        assert motion.duration is not None
        motion.elapsed += dt
        if motion.elapsed >= motion.duration:
            pose = self._pose(drone)
            motion.command.result = {
                "dropped": True, "payload_name": motion.payload_name, "drop_pose": pose,
                "landing_pose": {**pose, "z": 0.0},
            }
            self._stop(drone, "SUCCEEDED")
        else:
            motion.command.progress = 0.5 + 0.5 * motion.elapsed / motion.duration

    def _advance(self, drone: Drone, motion: Motion, dt: float) -> None:
        if motion.skill == "HOVER":
            motion.elapsed += dt
            if motion.duration is not None and motion.elapsed >= motion.duration:
                self._stop(drone, "SUCCEEDED")
            elif motion.duration is not None:
                motion.command.progress = motion.elapsed / motion.duration
            return
        if motion.skill == DROP_PAYLOAD and not motion.waypoints:
            self._hold_for_drop(drone, motion, dt)
            return

        budget = motion.speed * dt
        start = drone.position
        # 每帧可走过多个返航航段，剩余运动量仍受同一帧的速度预算约束。
        while motion.waypoints:
            target = motion.waypoints[0]
            remaining = dist(drone.position, target)
            if remaining > budget:
                ratio = budget / remaining
                x, y, z = drone.position
                drone.position = (
                    x + (target[0] - x) * ratio,
                    y + (target[1] - y) * ratio,
                    z + (target[2] - z) * ratio,
                )
                break
            drone.position = motion.waypoints.popleft()
            budget -= remaining

        # 在速度预算内精确停到目标点，满足 GOTO 的水平和垂直误差门限。
        if not motion.waypoints:
            if motion.yaw is not None:
                drone.yaw = atan2(sin(motion.yaw), cos(motion.yaw))
            if motion.skill == DROP_PAYLOAD:
                drone.velocity = (0.0, 0.0, 0.0)
                # 到达后的剩余 tick 时间计入悬停，不重复计算飞行时间。
                self._hold_for_drop(drone, motion, budget / motion.speed)
            else:
                self._stop(drone, "SUCCEEDED")
            return
        x, y, z = drone.position
        drone.velocity = ((x - start[0]) / dt, (y - start[1]) / dt, (z - start[2]) / dt)
        points = [drone.position, *motion.waypoints]
        remaining_path = sum(dist(left, right) for left, right in zip(points, points[1:]))
        flight_progress = max(0.0, 1.0 - remaining_path / motion.length)
        motion.command.progress = flight_progress * (0.5 if motion.skill == DROP_PAYLOAD else 1.0)


def parse_positions(ids: list[str], overrides: dict[str, Any]) -> dict[str, Position]:
    adapter = TypeAdapter(Position, config=ConfigDict(allow_inf_nan=False))
    if set(overrides) - set(ids):
        raise ValueError("初始坐标包含未配置的无人机 ID")
    positions = {
        drone_id: adapter.validate_python(overrides.get(drone_id, (float(index), 0.0, 0.0)))
        for index, drone_id in enumerate(ids)
    }
    if any(point[2] != 0 for point in positions.values()):
        raise ValueError("初始起飞点 z 须为 0")
    return positions
