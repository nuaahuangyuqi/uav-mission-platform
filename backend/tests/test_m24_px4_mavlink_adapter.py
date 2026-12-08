import asyncio
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from math import dist, hypot, isfinite, pi
from pathlib import Path
from random import Random
from sys import modules
from typing import Any

import pytest
import pytest_asyncio
from pydantic import BaseModel
from pymavlink.dialects.v20 import common as mav

from test_drone_adapter_compliance import ignore_progress, wait_until
from ump.core.clock import MonotonicClock
from ump.core.models import FleetTransform, FrameConfig, GeoTransformer
from ump.core.models.geo import GeoOrigin, PointENU
from ump.core.registry import PluginRegistry
from ump.core.world_store import WorldStore
from ump.interfaces import L0_REQUIRED_SKILLS, ProgressCallback

pytestmark = pytest.mark.asyncio
PLUGIN = Path(__file__).resolve().parents[2] / "plugins/drones/px4_mavlink_adapter"
SITL_URL = os.environ.get("PX4_MAVLINK_URL")
HOME = GeoOrigin(lat=47.397742, lon=8.545594, alt_amsl=488)
ARM_DENIAL = "Arming denied: Resolve system health failures first"


class FakePx4(asyncio.DatagramProtocol):
    """本地 UDP 对端。每帧均由 pymavlink 编解码，行为只覆盖验收需要。"""

    def __init__(self, airborne: bool, ground_down: float = 0.0) -> None:
        self.peer: tuple[str, int] | None = None
        self.mav = mav.MAVLink(self, srcSystem=27, srcComponent=mav.MAV_COMP_ID_AUTOPILOT1)
        self.mode = (6, 0) if airborne else (3, 0)
        self.armed = airborne
        self.ground_down = ground_down
        self.position = (0.0, 0.0, ground_down - (1.5 if airborne else 0.0))
        self.deny_arm = False
        self.velocity = (0.0, 0.0, 0.0)
        self.yaw = 0.0
        self.goal = self.position
        self.telemetry = True
        self.emit_home = True
        self.emit_global = False
        self.emit_local = True
        self.setpoints: list[mav.MAVLink_set_position_target_local_ned_message] = []
        self.commands: list[mav.MAVLink_command_long_message] = []
        self.first_setpoint_at = 0.0
        self.offboard_request_at = 0.0
        self.time_ms = 0

    def connection_made(self, transport: asyncio.DatagramTransport) -> None:
        self.transport = transport

    def write(self, data: bytes) -> None:
        if self.peer is not None:
            self.transport.sendto(data, self.peer)

    def datagram_received(self, data: bytes, addr: tuple[str, int]) -> None:
        self.peer = addr
        for message in self.mav.parse_buffer(data) or ():
            assert message.get_msgbuf()[0] == 0xFD
            kind = message.get_type()
            if kind == "SET_POSITION_TARGET_LOCAL_NED":
                assert (message.target_system, message.target_component) == (27, 1)
                assert message.coordinate_frame == mav.MAV_FRAME_LOCAL_NED
                if not self.setpoints:
                    self.first_setpoint_at = asyncio.get_running_loop().time()
                self.setpoints.append(message)
                if not message.type_mask & mav.POSITION_TARGET_TYPEMASK_X_IGNORE:
                    self.goal = message.x, message.y, message.z
                    self.yaw = message.yaw
            elif kind == "COMMAND_LONG":
                self.commands.append(message)
                self._command(message)

    def _command(self, message: mav.MAVLink_command_long_message) -> None:
        assert (message.target_system, message.target_component) == (27, 1)
        command = message.command
        if command == mav.MAV_CMD_DO_SET_MODE:
            self.mode = int(message.param2), int(message.param3)
            if self.mode == (6, 0):
                self.offboard_request_at = asyncio.get_running_loop().time()
            if self.mode == (4, 3):
                self.goal = self.position
        elif command == mav.MAV_CMD_COMPONENT_ARM_DISARM:
            if message.param1 and self.deny_arm:
                text = ARM_DENIAL.encode()
                self.mav.command_ack_send(command, mav.MAV_RESULT_DENIED, 0, 0, 255, 190)
                self.mav.statustext_send(mav.MAV_SEVERITY_ERROR, text[:50], 1, 0)
                self.mav.statustext_send(mav.MAV_SEVERITY_ERROR, text[50:], 1, 1)
                return
            self.armed = bool(message.param1)
        elif command in {mav.MAV_CMD_NAV_LAND, mav.MAV_CMD_NAV_RETURN_TO_LAUNCH}:
            self.mode = 4, (6 if command == mav.MAV_CMD_NAV_LAND else 5)
            xy = self.position[:2] if self.mode == (4, 6) else (0.0, 0.0)
            self.goal = (*xy, self.ground_down)
        if self.telemetry:
            self.mav.command_ack_send(command, mav.MAV_RESULT_ACCEPTED, 100, 0, 255, 190)

    async def run(self) -> None:
        period = 0.02
        while True:
            self.time_ms += 20
            old = self.position
            if self.armed and self.mode in {(6, 0), (4, 3), (4, 5), (4, 6)}:
                error = dist(old, self.goal)
                if error > 0:
                    ratio = min(1, 12 * period / error)
                    self.position = tuple(a + (b - a) * ratio for a, b in zip(old, self.goal))
            self.velocity = tuple((a - b) / period for a, b in zip(self.position, old))
            if self.mode in {(4, 5), (4, 6)} and self.position[2] == self.ground_down:
                self.armed = False
            if self.telemetry:
                self._publish()
            await asyncio.sleep(period)

    def _publish(self) -> None:
        base_mode = mav.MAV_MODE_FLAG_CUSTOM_MODE_ENABLED
        if self.armed:
            base_mode |= mav.MAV_MODE_FLAG_SAFETY_ARMED
        self.mav.heartbeat_send(
            mav.MAV_TYPE_QUADROTOR, mav.MAV_AUTOPILOT_PX4, base_mode,
            self.mode[0] << 16 | self.mode[1] << 24, mav.MAV_STATE_ACTIVE,
        )
        self.mav.extended_sys_state_send(
            mav.MAV_VTOL_STATE_UNDEFINED,
            mav.MAV_LANDED_STATE_IN_AIR if self.position[2] < self.ground_down - 0.005 else mav.MAV_LANDED_STATE_ON_GROUND,
        )
        if self.emit_local:
            self.mav.local_position_ned_send(self.time_ms, *self.position, *self.velocity)
        self.mav.attitude_send(self.time_ms, 0, 0, self.yaw, 0, 0, 0)
        self.mav.sys_status_send(0, 0, 0, 0, 12000, 0, 86, 0, 0, 0, 0, 0, 0)
        lat, lon, alt = round(HOME.lat * 1e7), round(HOME.lon * 1e7), round(HOME.alt_amsl * 1000)
        if self.emit_home:
            self.mav.home_position_send(lat, lon, alt, 0, 0, self.ground_down, [1, 0, 0, 0], 0, 0, 0)
        if self.emit_global:
            self.mav.global_position_int_send(self.time_ms, lat, lon, alt, 0, 0, 0, 0, 0)


def adapter_class() -> type:
    registry = PluginRegistry()
    registry.scan(PLUGIN)
    return type(registry.get("px4_mavlink_adapter").plugin)


Target = tuple[Any, FakePx4, BaseModel, FrameConfig, WorldStore]


@asynccontextmanager
async def local_target(
    *, airborne: bool = True, frame: FrameConfig | None = None, global_only: bool = False, ground_down: float = 0.0,
) -> AsyncIterator[Target]:
    fake = FakePx4(airborne, ground_down)
    if global_only:
        fake.emit_global, fake.emit_local, fake.emit_home = True, False, False
    transport, _ = await asyncio.get_running_loop().create_datagram_endpoint(
        lambda: fake, local_addr=("127.0.0.1", 0),
    )
    task = asyncio.create_task(fake.run())
    clock = MonotonicClock()
    world = WorldStore(clock)
    adapter = adapter_class()(clock=clock, world_store=world)
    port = transport.get_extra_info("sockname")[1]
    config = adapter.get_config_model()(
        connection_url=f"udpout:127.0.0.1:{port}", target_system=27,
        offboard_hz=50, default_speed=10, connect_timeout_sec=2, command_timeout_sec=5,
        payloads=["research_camera"],
    )
    frame = frame if frame is not None else FrameConfig()
    try:
        await adapter.connect(config, frame)
        yield adapter, fake, config, frame, world
    finally:
        await adapter.disconnect()
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task
        transport.close()


@pytest_asyncio.fixture
async def target() -> AsyncIterator[Target]:
    async with local_target() as value:
        yield value


async def execute(
    adapter: Any, cmd_id: str, skill: str, params: dict[str, Any], progress: ProgressCallback = ignore_progress,
) -> dict[str, Any]:
    return await asyncio.wait_for(adapter.execute_skill(cmd_id, skill, params, progress), 6)


async def test_l0_capabilities(target: Target) -> None:
    adapter, _, _, _, _ = target
    assert adapter.get_capabilities() == (list(L0_REQUIRED_SKILLS), ["research_camera"])
    assert adapter.get_latest_state().battery_pct == 86


async def test_connection_idempotence_and_release(target: Target) -> None:
    adapter, _, config, frame, _ = target
    reader, link = adapter._reader, adapter._link
    sock = link._socket
    await adapter.connect(config, frame)
    assert adapter._reader is reader and adapter._link is link
    holding = asyncio.create_task(execute(adapter, "disconnect", "HOVER", {}))
    await wait_until(lambda: adapter.get_latest_state().active_cmd_id == "disconnect")
    await adapter.disconnect()
    await adapter.disconnect()
    assert (await holding)["status"] == "FAILED"
    assert reader.done() and sock.fileno() == -1
    assert adapter._link is adapter._reader is adapter._action is None
    await adapter.connect(config, frame)
    assert adapter._link is not link and adapter.get_latest_state().drone_id == config.drone_id


async def test_repeat_takeoff_immediately_at_height() -> None:
    async with local_target(airborne=False) as (adapter, fake, _, _, _):
        result = await execute(adapter, "first", "TAKEOFF", {"altitude": 1.5})
        assert result["status"] == "SUCCEEDED", result
        control_commands = [message for message in fake.commands if message.command in {
            mav.MAV_CMD_DO_SET_MODE, mav.MAV_CMD_COMPONENT_ARM_DISARM,
        }]
        assert [message.command for message in control_commands] == [
            mav.MAV_CMD_DO_SET_MODE, mav.MAV_CMD_COMPONENT_ARM_DISARM,
        ]
        assert fake.offboard_request_at - fake.first_setpoint_at > 1.0
        assert fake.setpoints[0].z == pytest.approx(0)
        before = len(fake.commands)
        async with asyncio.timeout(0.1):
            result = await execute(adapter, "same-height", "TAKEOFF", {"altitude": 1.5})
        assert result["status"] == "SUCCEEDED" and len(fake.commands) == before
        assert fake.position[2] == pytest.approx(-1.5)
        result = await execute(adapter, "land", "LAND", {})
        assert result["status"] == "SUCCEEDED" and not fake.armed
        assert adapter.get_latest_state().status == "IDLE"


async def test_duplicate_cmd_id_reuses_cached_result(target: Target) -> None:
    adapter, fake, _, _, _ = target
    first = {"x": 1.0, "y": 0.0, "z": 1.5}
    a = asyncio.create_task(execute(adapter, "cached", "GOTO", first))
    b = asyncio.create_task(execute(adapter, "cached", "GOTO", first | {"x": 7}))
    result, duplicate = await asyncio.gather(a, b)
    assert duplicate == result and result["status"] == "SUCCEEDED"
    assert fake.position[1] == pytest.approx(1)
    assert (await execute(adapter, "move-on", "GOTO", first | {"x": 2}))["status"] == "SUCCEEDED"
    count = len(fake.setpoints)
    assert await execute(adapter, "cached", "GOTO", first) == result
    await asyncio.sleep(0.06)
    assert fake.position[1] == pytest.approx(2)
    assert all(setpoint.y == pytest.approx(2) for setpoint in fake.setpoints[count:])


async def test_goto_progress_and_terminal_position(target: Target) -> None:
    adapter, fake, _, _, world = target
    updates: list[float] = []

    async def progress(value: float) -> None:
        updates.append(value)

    result = await execute(adapter, "position", "GOTO", {"x": 3.0, "y": 2.0, "z": 2.0, "speed": 6}, progress)
    assert result["status"] == "SUCCEEDED", result
    assert any(0 < value < 1 for value in updates) and updates[-1] == 1
    assert updates == sorted(updates)
    pose = adapter.get_latest_state().pose
    assert hypot(pose.x - 3, pose.y - 2) < 0.5 and abs(pose.z - 2) < 0.3
    assert fake.position == pytest.approx((2.0, 3.0, -2.0))
    await wait_until(lambda: adapter._latest.pose == pose)
    assert (await world.snapshot()).drones[adapter.drone_id].pose == pose


async def test_cancel_confirms_new_braked_telemetry_within_500ms(target: Target) -> None:
    adapter, fake, _, _, _ = target
    moving = asyncio.create_task(execute(adapter, "brake", "GOTO", {"x": 10, "y": 0, "z": 1.5}))
    await wait_until(lambda: abs(fake.velocity[1]) > 1)
    started = asyncio.get_running_loop().time()
    assert await adapter.cancel_skill("brake")
    assert asyncio.get_running_loop().time() - started < 0.5
    assert fake.velocity == (0, 0, 0)
    assert adapter.get_latest_state().status == "HOVERING"
    assert (await moving)["status"] == "PREEMPTED"
    hold = asyncio.create_task(execute(adapter, "no-brake-sample", "HOVER", {}))
    await wait_until(lambda: adapter.get_latest_state().active_cmd_id == "no-brake-sample")
    fake.telemetry = False
    assert not await adapter.cancel_skill("no-brake-sample")
    assert (await hold)["status"] == "PREEMPTED"


async def test_telemetry_outage_recovers_without_stale_completion(target: Target) -> None:
    adapter, fake, _, _, _ = target
    moving = asyncio.create_task(execute(adapter, "recovery", "GOTO", {"x": 3, "y": 0, "z": 1.5, "speed": 5}))
    await wait_until(lambda: fake.position[1] > 0.3)
    fake.telemetry = False
    await asyncio.sleep(0.25)
    assert not moving.done()
    fake.telemetry = True
    result = await moving
    assert result["status"] == "SUCCEEDED", result
    assert fake.position[1] == pytest.approx(3)
    result = await execute(adapter, "timed-hover", "HOVER", {"duration": 0.08})
    assert result["status"] == "SUCCEEDED"


async def test_emergency_hover_isolates_late_old_result(target: Target) -> None:
    adapter, fake, _, _, _ = target
    release = asyncio.Event()
    entered = asyncio.Event()

    async def delayed_progress(value: float) -> None:
        if value > 0 and not entered.is_set():
            entered.set()
            await release.wait()

    old = asyncio.create_task(execute(adapter, "old", "GOTO", {"x": 9, "y": 0, "z": 1.5}, delayed_progress))
    await asyncio.wait_for(entered.wait(), 2)
    await adapter.emergency_stop("HOVER")
    await wait_until(lambda: adapter.get_latest_state().status == "HOVERING")
    assert not old.done() and adapter.get_latest_state().active_cmd_id is None
    new = asyncio.create_task(execute(adapter, "new", "GOTO", {"x": 2, "y": 0, "z": 1.5, "speed": 3}))
    await wait_until(lambda: adapter.get_latest_state().active_cmd_id == "new")
    release.set()
    assert (await old)["status"] == "PREEMPTED"
    fake.mav.command_ack_send(mav.MAV_CMD_DO_SET_MODE, mav.MAV_RESULT_DENIED, 0, 0, 255, 190)
    assert adapter.get_latest_state().active_cmd_id == "new"
    assert (await new)["status"] == "SUCCEEDED"
    assert fake.position[1] == pytest.approx(2)
    assert (await execute(adapter, "rtl", "RTL", {"return_altitude": 2}))["status"] == "SUCCEEDED"
    assert not fake.armed and adapter.get_latest_state().status == "IDLE"


async def test_enu_ned_heading_and_indoor_frame(target: Target) -> None:
    adapter, fake, _, _, _ = target
    frame = FrameConfig(fleet_transform=FleetTransform(offset_x=10, offset_y=3, offset_z=0.5, yaw_offset=pi / 2))
    pose = (await adapter.update_frame(frame)).pose
    assert (pose.x, pose.y, pose.z, abs(pose.yaw)) == pytest.approx((10, 3, 2, pi))
    result = await execute(adapter, "transform", "GOTO", {"x": 8, "y": 4, "z": 2.5, "yaw": 0})
    assert result["status"] == "SUCCEEDED", result
    assert fake.position == pytest.approx((2, 1, -2))
    assert abs(fake.yaw) == pytest.approx(pi, abs=1e-6)
    pose = adapter.get_latest_state().pose
    assert (pose.x, pose.y, pose.z, pose.yaw) == pytest.approx((8, 4, 2.5, 0), abs=1e-6)
    unshifted = adapter.state_in_frame(FrameConfig()).pose
    assert (unshifted.x, unshifted.y, unshifted.z) == pytest.approx((1, 2, 2))


async def test_outdoor_home_projection_and_global_only_fallback() -> None:
    frame = FrameConfig(mode="outdoor", geo_origin=GeoOrigin(lat=HOME.lat - 0.00003, lon=HOME.lon + 0.00006,
                                                             alt_amsl=HOME.alt_amsl - 0.2))
    task = GeoTransformer(frame)
    wire = GeoTransformer(FrameConfig(mode="outdoor", geo_origin=HOME))
    expected_home = task.lla_to_enu(HOME.lat, HOME.lon, HOME.alt_amsl)
    async with local_target(frame=frame) as (adapter, fake, _, _, _):
        state = adapter.get_latest_state()
        expected_pose = task.lla_to_enu(*wire.enu_to_lla(PointENU(x=0, y=0, z=1.5)))
        for actual, expected in ((state.pose, expected_pose), (state.home_pose, expected_home)):
            assert (actual.x, actual.y, actual.z) == pytest.approx((expected.x, expected.y, expected.z), abs=1e-5)
        desired = task.lla_to_enu(*wire.enu_to_lla(PointENU(x=1, y=2, z=2)))
        result = await execute(adapter, "outdoor", "GOTO", desired.model_dump(exclude_none=True))
        assert result["status"] == "SUCCEEDED", result
        assert fake.position == pytest.approx((2, 1, -2), abs=1e-5)
    async with local_target(frame=frame, airborne=False, global_only=True) as (adapter, _, _, _, _):
        pose = adapter.get_latest_state().pose
        assert (pose.x, pose.y, pose.z) == pytest.approx((expected_home.x, expected_home.y, 0.0), abs=1e-5)
        result = await execute(adapter, "no-local", "TAKEOFF", {"altitude": 2})
        assert result["status"] == "FAILED" and "本地位姿" in result["error"]


async def test_posctl_override_stops_offboard_and_mode_commands(target: Target) -> None:
    adapter, fake, _, _, world = target
    move = asyncio.create_task(execute(adapter, "manual", "GOTO", {"x": 8, "y": 0, "z": 1.5}))
    await wait_until(lambda: fake.position[1] > 0.3)
    fake.mode = (3, 0)
    result = await move
    assert result["status"] == "PREEMPTED" and result["error"] == "遥控器人工接管(MANUAL)"
    assert adapter.get_latest_state().status == "MANUAL"
    mode_commands = len(fake.commands)
    await adapter.emergency_stop("RTL")
    rejected = await execute(adapter, "reclaim", "GOTO", {"x": 2, "y": 0, "z": 1.5})
    assert rejected["status"] == "FAILED"
    await asyncio.sleep(0.04)  # 排尽切换前已经在 UDP 链路中的报文。
    before = len(fake.setpoints), len(fake.commands)
    assert before[1] == mode_commands
    await asyncio.sleep(0.08)
    assert (len(fake.setpoints), len(fake.commands)) == before
    assert (await world.snapshot()).drones[adapter.drone_id].status == "MANUAL"


async def test_arm_denied_returns_complete_px4_text_within_one_second() -> None:
    async with local_target(airborne=False) as (adapter, fake, _, _, _):
        # 已在 Offboard，计时覆盖整个 TAKEOFF 调用，且不跳过真实的解锁报文往返。
        fake.mode, fake.deny_arm = (6, 0), True
        await wait_until(lambda: adapter._telemetry.mode == (6, 0))
        async with asyncio.timeout(1.0):
            result = await execute(adapter, "denied", "TAKEOFF", {"altitude": 3})
        assert result["status"] == "FAILED" and result["error"] == f"PX4 拒绝解锁(DENIED)：{ARM_DENIAL}"
        assert not fake.armed


async def test_position_setpoint_ignores_velocity_feedforward(target: Target) -> None:
    adapter, fake, _, _, _ = target
    result = await execute(adapter, "mask", "GOTO", {"x": 0.5, "y": 0, "z": 1.5})
    velocity_bits = (mav.POSITION_TARGET_TYPEMASK_VX_IGNORE | mav.POSITION_TARGET_TYPEMASK_VY_IGNORE
                     | mav.POSITION_TARGET_TYPEMASK_VZ_IGNORE)
    assert result["status"] == "SUCCEEDED" and fake.setpoints
    assert all(point.type_mask & velocity_bits == velocity_bits for point in fake.setpoints)


async def test_ground_offset_round_trip_and_takeoff_settling() -> None:
    indoor = FrameConfig(fleet_transform=FleetTransform(offset_z=0.7))
    outdoor = FrameConfig(mode="outdoor", geo_origin=HOME.model_copy(update={"alt_amsl": HOME.alt_amsl - 4}))
    for frame in (indoor, outdoor):
        async with local_target(airborne=False, frame=frame, ground_down=0.28) as (adapter, fake, _, _, world):
            state = adapter.get_latest_state()
            assert state.pose.z == state.home_pose.z == (await world.snapshot()).drones[adapter.drone_id].pose.z == 0.0
            result = await execute(adapter, "climb", "TAKEOFF", {"altitude": 3})
            assert result["status"] == "SUCCEEDED", result
            assert fake.ground_down - fake.position[2] == pytest.approx(3.0)
            assert fake.setpoints[-1].z == pytest.approx(-2.72)
            state = adapter.get_latest_state()
            assert state.pose.z == pytest.approx(3.0) and state.home_pose.z == pytest.approx(0.0)


async def test_ground_anchor_moves_and_releases_on_arm() -> None:
    async with local_target(airborne=False) as (adapter, fake, _, _, world):
        anchor = adapter.get_latest_state().pose
        rng = Random(25)
        for _ in range(6):
            north, east = rng.uniform(-0.12, 0.12), rng.uniform(-0.12, 0.12)
            fake.position = (north, east, 0)
            await wait_until(lambda: adapter._telemetry.local.x == pytest.approx(east))
            assert adapter.get_latest_state().pose == (await world.snapshot()).drones[adapter.drone_id].pose == anchor
        fake.position, fake.yaw = (0, 0.5, 0), -pi / 2 + 0.01
        await wait_until(lambda: adapter.get_latest_state().pose.x == 0.5)
        anchor = adapter.get_latest_state().pose
        fake.position, fake.yaw = (0, 0.6, 0), -pi / 2 - 0.01
        await wait_until(lambda: adapter._telemetry.local.x == pytest.approx(0.6))
        assert adapter.get_latest_state().pose == anchor  # 偏航跨 ±π，实际仅变 0.02 rad。
        result = await execute(adapter, "free", "TAKEOFF", {"altitude": 1})
        assert result["status"] == "SUCCEEDED", result
        assert fake.setpoints[0].y == pytest.approx(0.6) and fake.position[1] == pytest.approx(0.6)
        assert adapter.get_latest_state().pose.x == pytest.approx(0.6)


@pytest_asyncio.fixture
async def px4_rc_target(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[tuple[Any, FakePx4]]:
    adapter_type = adapter_class()
    link_type = modules[adapter_type.__module__].MavlinkIO
    adapter = adapter_type()
    fake = FakePx4(airborne=False)

    async def open_link(_url: str, receive: Any, lost: Any) -> Any:
        # 双向仍通过 MAVLink 字节流，进程内传输使本组用例无需绑定回环端口。
        link = link_type("udpout", receive, lost)

        def from_fake(data: bytes) -> None:
            for message in link.mav.parse_buffer(data) or ():
                receive(message)

        fake.write = from_fake
        link.write = lambda data: fake.datagram_received(data, ("127.0.0.1", 14540))
        return link

    monkeypatch.setattr(link_type, "open", staticmethod(open_link))
    task = asyncio.create_task(fake.run())
    try:
        await adapter.connect(adapter.get_config_model()(offboard_hz=50), FrameConfig())
        yield adapter, fake
    finally:
        await adapter.disconnect()
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task


def is_velocity(point: mav.MAVLink_set_position_target_local_ned_message) -> bool:
    return bool(point.type_mask & mav.POSITION_TARGET_TYPEMASK_X_IGNORE)


async def test_px4_rc_masks_axes_center_and_deadman(px4_rc_target: tuple[Any, FakePx4]) -> None:
    adapter, fake = px4_rc_target
    assert adapter.supports_manual_control and adapter.supports_single_commands
    assert not await adapter.set_manual_control(1, 0, 1, 0)
    assert not fake.setpoints and not fake.armed
    assert (await execute(adapter, "rc-takeoff", "TAKEOFF", {"altitude": 1.5}))["status"] == "SUCCEEDED"

    heading = {"x": 0, "y": 0, "z": 1.5, "yaw": 0.0}
    assert (await execute(adapter, "rc-heading", "GOTO", heading))["status"] == "SUCCEEDED"
    await wait_until(lambda: adapter._telemetry.yaw_ned == pytest.approx(pi / 2))
    assert await adapter.set_manual_control(1, 0.5, 0.4, 0.6)
    await wait_until(lambda: is_velocity(fake.setpoints[-1]))
    point = fake.setpoints[-1]
    assert (point.vx, point.vy, point.vz, point.yaw_rate) == pytest.approx((-0.5, 1, -0.4, 0.6))
    assert point.type_mask == (
        mav.POSITION_TARGET_TYPEMASK_X_IGNORE | mav.POSITION_TARGET_TYPEMASK_Y_IGNORE | mav.POSITION_TARGET_TYPEMASK_Z_IGNORE
        | mav.POSITION_TARGET_TYPEMASK_AX_IGNORE | mav.POSITION_TARGET_TYPEMASK_AY_IGNORE
        | mav.POSITION_TARGET_TYPEMASK_AZ_IGNORE | mav.POSITION_TARGET_TYPEMASK_YAW_IGNORE
    )
    assert await adapter.set_manual_control(0, 0, 0, 0)
    await wait_until(lambda: not is_velocity(fake.setpoints[-1]))
    assert (await execute(adapter, "rc-next", "GOTO", {"x": 0.6, "y": 0, "z": 1.5}))["status"] == "SUCCEEDED"

    assert await adapter.set_manual_control(0, 1, 0, 0)
    await wait_until(lambda: is_velocity(fake.setpoints[-1]))
    await wait_until(lambda: not is_velocity(fake.setpoints[-1]))
    hold = fake.setpoints[-1]
    assert (hold.x, hold.y, hold.z) == pytest.approx(fake.position)
    assert adapter._telemetry.mode == (6, 0) and adapter._rc_velocity is None


async def test_px4_rc_yields_to_native_rtl_and_physical_override(px4_rc_target: tuple[Any, FakePx4]) -> None:
    adapter, fake = px4_rc_target
    assert (await execute(adapter, "emergency-takeoff", "TAKEOFF", {"altitude": 1.5}))["status"] == "SUCCEEDED"
    assert await adapter.set_manual_control(1, 0, 0, 0)
    await wait_until(lambda: is_velocity(fake.setpoints[-1]))
    await adapter.emergency_stop("RTL")
    assert fake.commands[-1].command == mav.MAV_CMD_NAV_RETURN_TO_LAUNCH
    assert not await adapter.set_manual_control(1, 0, 0, 0)
    await wait_until(lambda: adapter.get_latest_state().status == "IDLE")

    assert (await execute(adapter, "pilot-takeoff", "TAKEOFF", {"altitude": 1.5}))["status"] == "SUCCEEDED"
    assert await adapter.set_manual_control(1, 0, 0, 0)
    await wait_until(lambda: is_velocity(fake.setpoints[-1]))
    fake.mode = (3, 0)
    await wait_until(lambda: adapter.get_latest_state().status == "MANUAL")
    counts = len(fake.setpoints), len(fake.commands)
    position_seq = adapter._telemetry.position_seq
    assert not await adapter.set_manual_control(1, 0, 0, 0)
    assert await adapter.set_manual_control(0, 0, 0, 0)
    await wait_until(lambda: adapter._telemetry.position_seq >= 2 + position_seq)
    assert (len(fake.setpoints), len(fake.commands)) == counts


@pytest.mark.skipif(not SITL_URL, reason="设置 PX4_MAVLINK_URL 指向独立 PX4 SITL 以运行外部联调")
async def test_external_px4_sitl() -> None:
    adapter = adapter_class()()
    config = adapter.get_config_model()(connection_url=SITL_URL, connect_timeout_sec=20, command_timeout_sec=35)
    await adapter.connect(config, FrameConfig())
    try:
        initial = adapter.get_latest_state()
        assert initial.status == "IDLE"
        height = initial.pose.z + 1.5
        takeoff = await adapter.execute_skill("sitl-takeoff", "TAKEOFF", {"altitude": height}, ignore_progress)
        assert takeoff["status"] == "SUCCEEDED", takeoff
        progress = []

        async def on_progress(value: float) -> None:
            progress.append(value)

        result = await adapter.execute_skill("sitl-goto", "GOTO", {
            "x": initial.pose.x + 2, "y": initial.pose.y, "z": height, "speed": 1,
        }, on_progress)
        assert result["status"] == "SUCCEEDED" and progress[-1] == 1, result
        pose = adapter.get_latest_state().pose
        assert hypot(pose.x - initial.pose.x - 2, pose.y - initial.pose.y) < 0.5
        assert isfinite(pose.z) and abs(pose.z - height) < 0.3
    finally:
        try:
            result = await adapter.execute_skill("sitl-land", "LAND", {}, ignore_progress)
            assert result["status"] == "SUCCEEDED", result
            assert adapter.get_latest_state().status == "IDLE"
        finally:
            await adapter.disconnect()
