import asyncio
import importlib
import math
import socket
import sys
from collections import deque
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import WebSocketDisconnect
from fastapi.testclient import TestClient

from test_m26_fleet_control import SimulatedDrone
from ump.core.clock import ClockProvider, MonotonicClock, SimClock
from ump.core.models import FleetTransform, FrameConfig
from ump.core.registry import PluginManifest, PluginRegistry
from ump.core.world_store import WorldStore
from ump.interfaces import DronePlugin, L0_REQUIRED_SKILLS
from ump.main import app

PLUGIN = Path(__file__).resolve().parents[2] / "plugins/drones/tello_adapter"


def adapter_class() -> type[DronePlugin]:
    registry = PluginRegistry()
    registry.scan(PLUGIN)
    return type(registry.get("tello_adapter").plugin)


def module(name: str) -> Any:
    return importlib.import_module(f"{adapter_class().__module__.rpartition('.')[0]}.{name}")


class AcceleratedClock(MonotonicClock):
    def now(self) -> float:
        return super().now() * self.time_scale()

    def time_scale(self) -> float:
        return 8.0


class ManualClock(ClockProvider):
    stamp = 0.0

    def now(self) -> float:
        return self.stamp

    def time_scale(self) -> float:
        return 1.0


class FakeTello(asyncio.DatagramProtocol):
    def __init__(self, clock: ClockProvider, state_port: int) -> None:
        self.clock = clock
        self.state_port = state_port
        self.commands: list[str] = []
        self.sdk_sources: list[int] = []
        self.land_sources: list[int] = []
        self.rc_sources: list[int] = []
        self.battery_sources: list[int] = []
        self.battery_replies: deque[bytes | None] = deque()
        self.position = [0.0, 0.0, 0.0]
        self.yaw = 0
        self.silent = False
        self.send_state = True
        self.block_go = False
        self.block_takeoff = False
        self.stale_ok_before_battery = False
        self.block_land_reply = False
        self.reject_first_land = False
        self.pause_stop = False
        self.go_reply: tuple[str, int] | None = None
        self.stop_reply: tuple[str, int] | None = None
        self.motion: tuple[list[float], float, tuple[str, int]] | None = None
        self.peer: str | None = None

    def connection_made(self, transport: asyncio.DatagramTransport) -> None:
        self.transport = transport

    def emit(self, *, velocity: tuple[int, int, int] = (0, 0, 0), tof: str | None = None) -> None:
        height = round(self.position[2] * 100)
        vx, vy, vz = velocity
        state = (
            f"pitch:0;roll:0;yaw:{self.yaw};vgx:{vx};vgy:{vy};vgz:{vz};"
            f"tof:{height if tof is None else tof};h:{height};bat:85;"
        )
        if self.peer is not None and self.send_state:
            self.transport.sendto(state.encode(), (self.peer, self.state_port))

    async def run(self) -> None:
        previous = self.clock.now()
        while True:
            await self.clock.sleep(0.05)
            now = self.clock.now()
            if self.motion is None:
                self.emit(velocity=(4, 0, 0) if self.go_reply is not None else (0, 0, 0))
            else:
                velocity, remaining, peer = self.motion
                interval = min(now - previous, remaining)
                self.position = [point + speed * interval for point, speed in zip(self.position, velocity, strict=True)]
                self.emit(velocity=tuple(round(speed * 10) for speed in velocity))
                if interval >= remaining:
                    self.motion = None
                    self.transport.sendto(b"ok", peer)
                else:
                    self.motion = velocity, remaining - interval, peer
            previous = now

    def datagram_received(self, data: bytes, addr: tuple[str, int]) -> None:
        message = data.decode()
        self.commands.append(message)
        if message == "command":
            self.sdk_sources.append(addr[1])
        if message.startswith("rc "):
            self.rc_sources.append(addr[1])
        if self.silent or message.startswith("rc "):
            return
        if message == "command":
            self.peer = addr[0]
            self.emit()
        elif message == "takeoff":
            self.position[2] = 0.8
            self.emit()
            if self.block_takeoff:
                return
        elif message == "land":
            self.land_sources.append(addr[1])
            if self.reject_first_land:
                self.reject_first_land = False
                self.transport.sendto(b"error busy", addr)
                return
            self.position[2] = 0.0
            self.emit()
            if self.block_land_reply:
                return
        elif message.startswith("go "):
            if self.block_go:
                self.go_reply = addr
            else:
                x, y, z, speed = map(int, message.split()[1:])
                assert 20 < max(abs(x), abs(y), abs(z)) <= 500 and 10 <= speed <= 100
                duration = math.hypot(x, y, z) / speed
                self.motion = [value / (100 * duration) for value in (x, y, z)], duration, addr
            return
        elif message == "stop":
            self.motion = None
            if self.pause_stop:
                self.stop_reply = addr
                return
        elif message.startswith(("cw ", "ccw ")):
            angle = int(message.split()[1])
            self.yaw = (self.yaw + (angle if message.startswith("cw ") else -angle) + 180) % 360 - 180
        if message == "battery?":
            self.battery_sources.append(addr[1])
            if self.go_reply is not None or self.stale_ok_before_battery:
                # 旧动作的 ok 在数值回包之前到达。
                self.transport.sendto(b"ok", addr)
            reply = self.battery_replies.popleft() if self.battery_replies else b"85"
            if reply is not None:
                self.transport.sendto(reply, addr)
            return
        self.transport.sendto(b"ok", addr)

    def confirm_stop(self) -> None:
        assert self.stop_reply is not None
        self.go_reply = None
        self.transport.sendto(b"ok", self.stop_reply)


def free_udp_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@asynccontextmanager
async def udp_tello(
    clock: ClockProvider, *, command_port: int = 0, state_port: int | None = None, periodic: bool = True,
) -> AsyncIterator[tuple[FakeTello, int]]:
    fake = FakeTello(clock, state_port if state_port is not None else free_udp_port())
    transport, _ = await asyncio.get_running_loop().create_datagram_endpoint(
        lambda: fake, local_addr=("127.0.0.1", command_port),
    )
    task = asyncio.create_task(fake.run()) if periodic else None
    try:
        yield fake, transport.get_extra_info("sockname")[1]
    finally:
        if task is not None:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
        transport.close()


async def until(predicate: Callable[[], bool]) -> None:
    async with asyncio.timeout(2):
        while not predicate():
            await asyncio.sleep(0.005)


async def ignore_progress(_: float) -> None:
    pass


def settings(drone: DronePlugin, fake: FakeTello, port: int, **changes: Any) -> Any:
    return drone.get_config_model()(**({
        "host": "127.0.0.1", "command_port": port, "state_port": fake.state_port, "enable_video": False,
    } | changes))


def test_mac_direct_tello_interface_ignores_tunnel_and_other_subnets() -> None:
    interfaces = """\
utun5: flags=8051<UP,POINTOPOINT,RUNNING,MULTICAST> mtu 9000
    inet 192.168.10.8 --> 192.168.10.8 netmask 0xffffff00
en1: flags=8863<UP,BROADCAST,RUNNING,MULTICAST> mtu 1500
    inet 192.168.1.118 netmask 0xffffff00 broadcast 192.168.1.255
"""
    implementation = module("tello_io")
    assert implementation.direct_interface(interfaces, "192.168.10.1") is None
    wifi = """\
en0: flags=8863<UP,BROADCAST,RUNNING,MULTICAST> mtu 1500
    inet 192.168.10.2 netmask 0xffffff00 broadcast 192.168.10.255
"""
    assert implementation.direct_interface(interfaces + wifi, "192.168.10.1") == "en0"


@pytest.mark.asyncio
async def test_discovery_timeout_and_occupied_link(monkeypatch: pytest.MonkeyPatch) -> None:
    adapter_type = adapter_class()
    implementation = module("plugin")
    monkeypatch.setenv("UMP_TELLO_DISCOVER_HOST", "127.0.0.1")
    clock = MonotonicClock()
    async with udp_tello(clock) as (fake, port):
        source_port = free_udp_port()
        monkeypatch.setattr(implementation, "DEFAULT_HOST", "127.0.0.1")
        monkeypatch.setattr(implementation, "SDK_SOURCE_PORT", source_port)
        monkeypatch.setattr(implementation, "COMMAND_PORT", port)
        monkeypatch.setattr(implementation, "STATE_PORT", fake.state_port)
        found, = await adapter_type.discover(timeout_sec=0.15)
        assert found.endpoint == f"udp://127.0.0.1:{port}"
        assert found.config == {"host": "127.0.0.1", "enable_video": True}
        fake.silent = True
        assert await adapter_type.discover(timeout_sec=0.03) == []
        fake.silent = False
        drone = adapter_type(clock=clock)
        await drone.connect(settings(drone, fake, port), FrameConfig())
        try:
            assert fake.sdk_sources == [source_port] * 3
            commands = fake.commands.copy()
            assert await adapter_type.discover(timeout_sec=0.05) == []
            assert fake.commands == commands
        finally:
            await drone.disconnect()


@pytest.mark.asyncio
async def test_optical_flow_ground_anchor_frame_and_right_yaw() -> None:
    clock = ManualClock()
    async with udp_tello(clock, periodic=False) as (fake, port):
        drone = adapter_class()(clock=clock)
        fake.yaw = -20
        config = settings(drone, fake, port, home_x_m=1, home_y_m=2)
        await drone.connect(config, FrameConfig())

        async def sample(stamp: float, velocity: tuple[int, int, int], tof: str | None = None) -> None:
            clock.stamp = stamp
            fake.emit(velocity=velocity, tof=tof)
            await until(lambda: drone.get_latest_state().last_heartbeat_ts == stamp)

        try:
            await sample(0.2, (10, 5, 0))
            assert tuple(drone.get_latest_state().pose.model_dump().values()) == (1, 2, 0, 0)
            assert not await drone.set_manual_control(0.2, 0, 0, 0)
            assert "先起飞" in drone.manual_control_block_reason()
            fake.position[2] = 0.8
            await sample(0.3, (0, 0, 0), "65535")
            fake.yaw = 70
            await sample(1.0, (20, 10, 0))
            pose = drone.get_latest_state().pose
            assert (pose.x, pose.y, pose.z, pose.yaw) == pytest.approx((1.25, 1.5, 0.8, -math.pi / 2))
            frame = FrameConfig(fleet_transform=FleetTransform(offset_x=10, offset_y=-2, yaw_offset=math.pi / 2))
            assert drone.state_in_frame(frame).pose.x == pytest.approx(8.5)
            state = await drone.update_frame(frame)
            assert (state.pose.x, state.pose.y, state.pose.yaw) == pytest.approx((8.5, -0.75, 0))
            assert (state.home_pose.x, state.home_pose.y) == pytest.approx((8, -1))
            assert await drone.set_manual_control(0.4, -0.3, 0.2, 1.0)
            await until(lambda: "rc -30 40 20 50" in fake.commands)
            assert await drone.set_manual_control(0, 0, 0, 0)
        finally:
            await drone.disconnect()


@pytest.mark.asyncio
async def test_l0_segmentation_keepalive_and_confirmed_preemption() -> None:
    clock = AcceleratedClock()
    async with udp_tello(clock) as (fake, port):
        drone = adapter_class()(clock=clock)
        await drone.connect(settings(drone, fake, port, keepalive_interval_sec=0.5), FrameConfig(max_alt=2.0))

        async def execute(cmd_id: str, skill: str, **params: Any) -> dict:
            return await drone.execute_skill(cmd_id, skill, params, ignore_progress)

        try:
            assert set(drone.get_capabilities()[0]) == set(L0_REQUIRED_SKILLS)
            assert (await execute("too-high", "TAKEOFF", altitude=3))["status"] == "FAILED"
            initial, duplicate = await asyncio.gather(
                execute("takeoff", "TAKEOFF", altitude=1.4), execute("takeoff", "TAKEOFF", altitude=1.4),
            )
            assert initial == duplicate and initial["status"] == "SUCCEEDED", initial
            assert (await execute("already-airborne", "TAKEOFF", altitude=1.4))["status"] == "SUCCEEDED"
            assert fake.commands.count("takeoff") == 1
            assert drone.get_latest_state().pose.z == pytest.approx(1.4, abs=0.15)

            samples: list[float] = []

            async def progress(value: float) -> None:
                samples.append(value)

            outcome = await drone.execute_skill("long", "GOTO", {"x": 5.9, "y": -0.2, "z": 1.4, "speed": 0.9}, progress)
            assert outcome["status"] == "SUCCEEDED", outcome
            assert sum(message.startswith("go ") for message in fake.commands) >= 3  # 起飞补偿 + 两段航点
            assert samples == sorted(samples) and samples[-1] == 1 and any(0 < sample < 1 for sample in samples)
            assert drone.get_latest_state().pose.x == pytest.approx(5.9, abs=0.25)

            sent = fake.commands.count("battery?")
            assert (await execute("hover", "HOVER", duration=1.2))["status"] == "SUCCEEDED"
            assert fake.commands.count("battery?") > sent
            fake.block_go = fake.pause_stop = True
            flying = asyncio.create_task(execute("preempt", "GOTO", x=4, y=0, z=1.4))
            await until(lambda: fake.go_reply is not None)
            cancel = asyncio.create_task(drone.cancel_skill("preempt"))
            await until(lambda: fake.stop_reply is not None)
            assert fake.go_reply == fake.stop_reply
            assert fake.commands[-2:] == ["battery?", "stop"]
            assert not cancel.done() and not flying.done()
            fake.confirm_stop()
            assert await cancel
            assert (await flying)["status"] == "PREEMPTED"
            assert drone.get_latest_state().status == "HOVERING"
            assert (await execute("preempt", "GOTO", x=4, y=0, z=1.4))["status"] == "PREEMPTED"
            fake.block_go = fake.pause_stop = False

            holding = asyncio.create_task(execute("forever", "HOVER"))
            await until(lambda: drone.get_latest_state().active_cmd_id == "forever")
            await drone.emergency_stop("HOVER")
            assert (await holding)["status"] == "PREEMPTED"
            assert "emergency" not in fake.commands and "rc 0 0 0 0" in fake.commands

            assert (await execute("return", "RTL", return_altitude=1.4))["status"] == "SUCCEEDED"
            assert drone.get_latest_state().status == "IDLE"
            assert (await execute("lift", "TAKEOFF", altitude=0.8))["status"] == "SUCCEEDED"
            assert (await execute("land", "LAND"))["status"] == "SUCCEEDED"
            assert drone.get_latest_state().pose.z == 0
            assert (await execute("lift-again", "TAKEOFF", altitude=0.8))["status"] == "SUCCEEDED"
            await drone.emergency_stop("RTL")
            assert drone.get_latest_state().status == "IDLE"
        finally:
            await drone.disconnect()


@pytest.mark.asyncio
async def test_priority_landing_checks_telemetry_even_without_reply() -> None:
    clock = MonotonicClock()
    async with udp_tello(clock) as (fake, port):
        drone = adapter_class()(clock=clock)
        await drone.connect(settings(drone, fake, port, command_timeout_sec=0.25), FrameConfig())
        try:
            outcome = await drone.execute_skill("lift", "TAKEOFF", {"altitude": 0.8}, ignore_progress)
            assert outcome["status"] == "SUCCEEDED", outcome
            fake.block_land_reply = True
            outcome = await drone.execute_skill("land", "LAND", {}, ignore_progress)
            assert outcome["status"] == "SUCCEEDED" and drone.get_latest_state().pose.z == 0
            assert drone.get_latest_state().status == "IDLE"
            assert fake.commands[-2:] == ["land", "battery?"]
            assert "stop" not in fake.commands
            outcome = await drone.execute_skill("lift-again", "TAKEOFF", {"altitude": 0.8}, ignore_progress)
            assert outcome["status"] == "SUCCEEDED", outcome
        finally:
            await drone.disconnect()


def loop_factory(loop_name: str) -> Callable[[], asyncio.AbstractEventLoop]:
    return asyncio.new_event_loop if loop_name == "asyncio" else pytest.importorskip("uvloop").new_event_loop


@pytest.mark.parametrize("loop_name", ["asyncio", "uvloop"])
def test_action_timeout_keeps_source_and_flushes_late_ack(loop_name: str) -> None:
    async def check() -> None:
        clock = MonotonicClock()
        async with udp_tello(clock) as (fake, port):
            source_port = free_udp_port()
            link = module("tello_io").TelloIO(("127.0.0.1", port), clock, source_port=source_port)
            sock = link._connection()
            fake.block_go = fake.pause_stop = True
            try:
                with pytest.raises(TimeoutError):
                    await link.request("go 50 0 0 50", 0.03)
                stop = asyncio.create_task(link.request("stop", 0.5))
                await until(lambda: fake.stop_reply is not None)
                assert fake.commands == ["go 50 0 0 50", "battery?", "stop"]
                assert link._connection() is sock and sock.getsockname()[1] == source_port
                assert fake.go_reply == fake.stop_reply and fake.battery_sources == [source_port]
                assert not stop.done()
                fake.confirm_stop()
                assert await stop
            finally:
                link.close()

    with asyncio.Runner(loop_factory=loop_factory(loop_name)) as runner:
        runner.run(check())


@pytest.mark.asyncio
async def test_keepalive_tolerates_busy_then_faults_and_recovers() -> None:
    clock = AcceleratedClock()
    world = WorldStore(clock)
    async with udp_tello(clock) as (fake, port):
        drone = adapter_class()(clock=clock, world_store=world)
        # 忙回应打断连续丢包。第三次连续超时后的首个探针也丢包，后续数字回执恢复链路。
        fake.battery_replies.extend([None, None, b"error busy", None, None, None, None])
        await drone.connect(settings(drone, fake, port, keepalive_interval_sec=0.35), FrameConfig())
        try:
            await until(lambda: len(fake.battery_sources) == 6)
            assert drone.get_latest_state().status == "IDLE"
            await until(lambda: drone.get_latest_state().status == "FAULT")
            assert len(fake.battery_sources) == 6
            assert (await world.snapshot()).drones[drone.drone_id].status == "FAULT"
            await until(lambda: drone.get_latest_state().status == "IDLE")
            assert len(fake.battery_sources) >= 8
            assert (await world.snapshot()).drones[drone.drone_id].status == "IDLE"
        finally:
            await drone.disconnect()


def test_ws_control_refreshes_after_slow_preemption_and_separates_deadlines(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    clock = SimClock(10)
    monkeypatch.setattr("ump.main.SimClock", lambda **_: clock)
    monkeypatch.setenv("UMP_AUTO_CONNECT_SIM", "0")
    monkeypatch.setenv("UMP_CLOCK_MODE", "sim")
    monkeypatch.setenv("UMP_DB_PATH", ":memory:")
    monkeypatch.setenv("UMP_EXPERIMENTS_DIR", str(tmp_path / "runs"))
    monkeypatch.delenv("UMP_FLEET_AUTH_SECRET", raising=False)
    key = "demo"
    ids = {"drone_ids": [key]}
    moving, zero = (0, 0, 0.6, 0), (0, 0, 0, 0)
    with TestClient(app) as client:
        platform = app.state.platform
        platform.registry.register(PluginManifest(id="m28_rc_test", category="drone"), SimulatedDrone())
        client.post("/api/fleet/connect", json=ids | {"plugin_id": "m28_rc_test"}).raise_for_status()
        client.post("/api/fleet/authenticate", json=ids | {"action": "approve"}).raise_for_status()
        client.post("/api/fleet/activate", json=ids | {"activated": True}).raise_for_status()
        adapter = platform.drones[key]
        with client.websocket_connect(f"/ws/drones/{key}/control") as ws:
            assert ws.receive_json()["type"] == "snapshot"
            session = platform.manual.sessions[key]
            client.post(f"/api/drones/{key}/commands", json={"skill_name": "GOTO", "params": {
                "x": 2, "y": 0, "z": 2,
            }}).raise_for_status()
            adapter.allow_cancel.clear()
            ws.send_json({"type": "rc", "up_mps": 0.6})

            async def finish_preemption() -> None:
                await until(adapter.cancel_entered.is_set)
                clock.update(0.7, 10)
                adapter.allow_cancel.set()
                await until(lambda: adapter.frames == [moving])
                assert session.updated_at == 0.7 and session.moving

            def ping() -> None:
                ws.send_json({"type": "ping"})
                while (message := ws.receive_json())["type"] != "pong":
                    assert message["type"] == "snapshot"

            client.portal.call(finish_preemption)
            client.portal.call(clock.update, 1.25, 10)
            ping()
            assert session.updated_at == 1.25

            async def check_neutral() -> None:
                clock.update(1.5, 10)
                await until(lambda: adapter.frames == [moving, zero])
                assert platform.manual.sessions[key] is session and not session.moving

            client.portal.call(check_neutral)
            client.portal.call(clock.update, 3.8, 10)
            ping()
            assert platform.manual.sessions[key] is session and session.updated_at == 3.8

            async def expire() -> None:
                clock.update(6.9, 10)
                await until(lambda: key not in platform.manual.sessions)

            client.portal.call(expire)
            with pytest.raises(WebSocketDisconnect) as disconnected:
                while ws.receive_json()["type"] == "snapshot":
                    pass
            assert disconnected.value.code == 4409


@pytest.mark.parametrize("loop_name", ["asyncio", "uvloop"])
def test_video_pipeline_and_missing_decoder(
    loop_name: str, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
) -> None:
    with asyncio.Runner(loop_factory=loop_factory(loop_name)) as runner:
        runner.run(video_pipeline_and_missing_decoder(monkeypatch, caplog))


async def video_pipeline_and_missing_decoder(monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    implementation = module("plugin")
    monkeypatch.setattr(implementation, "find_ffmpeg", lambda: None)
    clock = AcceleratedClock()
    async with udp_tello(clock) as (fake, port):
        drone = adapter_class()(clock=clock)
        config = settings(drone, fake, port, enable_video=True, video_port=free_udp_port())
        await drone.connect(config, FrameConfig())
        try:
            assert not drone.get_capabilities()[1] and await drone.fetch_camera_frame("rgb") is None
            assert "未找到 ffmpeg" in caplog.text and "streamon" not in fake.commands
        finally:
            await drone.disconnect()

        # 用本机子进程模拟 ffmpeg 的两帧分片，验证 UDP、管道、切帧和进程回收。
        decoder = """
import sys
if sys.stdin.buffer.read(5) == bytes.fromhex('0000000165'):
    for chunk in ('00ff', 'd861ffd9ffd862ff', 'd9'):
        sys.stdout.buffer.write(bytes.fromhex(chunk))
        sys.stdout.buffer.flush()
sys.stdin.buffer.read()
"""
        spawn = asyncio.create_subprocess_exec

        async def start_decoder(_: str, *args: str, **options: Any) -> asyncio.subprocess.Process:
            assert "h264" in args and "mjpeg" in args
            assert "nobuffer" in args and "low_delay" in args
            return await spawn(sys.executable, "-u", "-c", decoder, **options)

        monkeypatch.setattr(implementation, "find_ffmpeg", lambda: "ffmpeg")
        monkeypatch.setattr(asyncio, "create_subprocess_exec", start_decoder)
        await drone.connect(config, FrameConfig())
        video = drone._video
        process = video._process
        replacement = None
        try:
            assert "streamon" in fake.commands and "rgb_camera" in drone.get_capabilities()[1]
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as video_source:
                video_source.sendto(bytes.fromhex("0000000165"), ("127.0.0.1", config.video_port))
            await until(lambda: drone._video.latest == b"\xff\xd8b\xff\xd9")
            assert await drone.fetch_camera_frame("rgb") == (b"\xff\xd8b\xff\xd9", "image/jpeg")
            assert await drone.fetch_camera_frame("depth") is None
            assert (await drone.fetch_camera_info())["width"] == 960
            process.kill()
            await until(lambda: drone._video is not None and drone._video is not video and drone._video.running)
            replacement = drone._video._process
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as video_source:
                video_source.sendto(bytes.fromhex("0000000165"), ("127.0.0.1", config.video_port))
            await until(lambda: drone._video.latest == b"\xff\xd8b\xff\xd9")
            assert fake.commands.count("streamon") == 2 and drone.get_latest_state().status == "IDLE"
        finally:
            await drone.disconnect()
        assert process.returncode is not None and replacement.returncode is not None and "streamoff" in fake.commands


@pytest.mark.parametrize("loop_name", ["asyncio", "uvloop"])
def test_discover_connect_and_activate_through_api(
    loop_name: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    with asyncio.Runner(loop_factory=loop_factory(loop_name)) as runner:
        runner.run(discover_connect_and_activate_through_api(monkeypatch, tmp_path))


async def discover_connect_and_activate_through_api(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("UMP_TELLO_DISCOVER_HOST", "127.0.0.1")
    monkeypatch.setenv("UMP_AUTO_CONNECT_SIM", "0")
    monkeypatch.setenv("UMP_CLOCK_MODE", "realtime")
    monkeypatch.setenv("UMP_DB_PATH", str(tmp_path / "fleet.db"))
    monkeypatch.setenv("UMP_EXPERIMENTS_DIR", str(tmp_path / "runs"))
    monkeypatch.delenv("UMP_FLEET_AUTH_SECRET", raising=False)
    implementation = module("plugin")
    monkeypatch.setattr(implementation, "find_ffmpeg", lambda: None)
    monkeypatch.setattr(implementation, "DEFAULT_HOST", "127.0.0.1")
    source_port = free_udp_port()
    monkeypatch.setattr(implementation, "SDK_SOURCE_PORT", source_port)
    async with (
        udp_tello(MonotonicClock()) as (fake, port),
        app.router.lifespan_context(app),
    ):
        monkeypatch.setattr(implementation, "COMMAND_PORT", port)
        monkeypatch.setattr(implementation, "STATE_PORT", fake.state_port)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            plugins = (await client.get("/api/plugins", params={"mode": "indoor"})).raise_for_status().json()
            schema, = (plugin["config_json_schema"] for plugin in plugins["drone"] if plugin["id"] == "tello_adapter")
            assert schema["x-ump-advanced-config"] is True and not schema.get("required")
            assert {name: schema["properties"][name]["default"] for name in (
                "drone_id", "host", "command_port", "state_port", "video_port", "enable_video",
            )} == {
                "drone_id": "tello_1", "host": "192.168.10.1", "command_port": 8889,
                "state_port": 8890, "video_port": 11111, "enable_video": True,
            }
            response = await client.post("/api/fleet/discover", json={"timeout_sec": 0.5, "plugin_ids": ["tello_adapter"]})
            found, = response.raise_for_status().json()
            config = found["config"] | {"command_port": port, "state_port": fake.state_port}
            spec = {"drone_id": found["suggested_drone_id"], "plugin_id": found["plugin_id"], "config": config}
            body = {
                "drones": [spec],
                "auto_authenticate": True, "auto_activate": True, "frame": {"max_alt": 0.75},
            }
            fast = body | {"drones": [spec | {"config": config | {"connect_timeout_sec": 0.15}}]}
            fake.silent = True
            reply_timeout = await client.post("/api/fleet/connect", json=fast)
            assert reply_timeout.status_code == 503 and "SDK 握手回执" in reply_timeout.json()["detail"]
            fake.silent, fake.send_state = False, False
            state_timeout = await client.post("/api/fleet/connect", json=fast)
            assert state_timeout.status_code == 503 and "首帧有效遥测" in state_timeout.json()["detail"]
            assert (await client.get("/api/fleet")).raise_for_status().json() == []
            fake.send_state = True
            response = await client.post("/api/fleet/connect", json=body)
            drone, = response.raise_for_status().json()
            assert drone["auth_status"] == "AUTHENTICATED" and drone["activated"]
            assert drone["display_status"] == "ACTIVE_IDLE" and drone["manual_control_supported"]
            assert drone["priority_land_supported"] and drone["default_manual_takeoff_altitude_m"] == 0.8
            live, = (await client.get("/api/drones")).raise_for_status().json()
            assert live["drone_id"] == drone["drone_id"] and live["battery_pct"] == 85

            # 一键接入须把平台场地限高传给在地面自主起飞的适配器。
            adapter = app.state.platform.drones[drone["drone_id"]]
            result = await adapter.execute_skill("low-ceiling", "TAKEOFF", {"altitude": 0.7}, ignore_progress)
            assert result["status"] == "FAILED" and "原生起飞高度" in result["error"]

            key = drone["drone_id"]
            (await client.post("/api/fleet/disconnect", json={"drone_ids": [key]})).raise_for_status()
            (await client.post("/api/fleet/connect", json=body | {"frame": {"max_alt": 2.0}})).raise_for_status()
            adapter = app.state.platform.drones[key]
            manual = app.state.platform.manual
            commands = f"/api/drones/{key}/commands"
            controls = f"/api/drones/{key}/manual_control"
            fake.block_takeoff = True
            (await client.post(commands, json={"skill_name": "TAKEOFF", "params": {"altitude": 0.8}})).raise_for_status()
            await until(lambda: adapter.get_latest_state().pose.z > 0.5)
            (await client.post(controls, json={})).raise_for_status()
            before = manual.sessions[key].updated_at
            blocked = await client.post(controls, json={"forward_mps": 0.2})
            assert blocked.status_code == 409 and manual.sessions[key].updated_at > before
            assert (await client.post(commands, json={"skill_name": "LAND", "params": {}})).status_code == 202
            await until(lambda: adapter.get_latest_state().status == "IDLE" and key not in manual.active)
            history = (await client.get(commands)).raise_for_status().json()["commands"]
            assert [(item["skill_name"], item["status"]) for item in history] == [
                ("LAND", "SUCCEEDED"), ("TAKEOFF", "PREEMPTED"),
            ]
            assert fake.land_sources == [source_port] and "stop" not in fake.commands

            fake.block_takeoff = False
            (await client.post(commands, json={"skill_name": "TAKEOFF", "params": {"altitude": 0.8}})).raise_for_status()
            await until(lambda: adapter.get_latest_state().status == "HOVERING")
            fake.pause_stop = True
            fake.reject_first_land = True
            hover = asyncio.create_task(client.post(f"/api/drones/{key}/emergency_stop", json={"mode": "HOVER"}))
            await until(lambda: fake.stop_reply is not None)
            command = await asyncio.wait_for(client.post(commands, json={"skill_name": "LAND"}), 1.0)
            assert command.status_code == 202
            await until(lambda: len(fake.land_sources) == 3 and adapter.get_latest_state().status == "IDLE"
                        and key not in manual.active)
            stop_response = await hover
            assert stop_response.status_code == 503 and "降落已接管" in stop_response.json()["detail"]
            assert fake.land_sources == [source_port] * 3 and fake.commands.count("stop") == 1

            (await client.post(commands, json={"skill_name": "TAKEOFF", "params": {"altitude": 0.8}})).raise_for_status()
            await until(lambda: adapter.get_latest_state().status == "HOVERING")
            fake.send_state = False
            adapter._heartbeat -= 4.0
            assert adapter.get_latest_state().status == "OFFLINE"
            offline = await client.post(commands, json={"skill_name": "LAND"})
            assert offline.status_code == 202
            await until(lambda: len(fake.land_sources) == 4)
            history = (await client.get(commands)).raise_for_status().json()
            assert history["active"]["status"] == "RUNNING"
            fake.send_state = True
            await until(lambda: adapter.get_latest_state().status == "IDLE" and key not in manual.active)

            # 原生起飞已稳定时不依赖 ACK。摇杆、保活和动作都沿用固定控制端口。
            adapter._config = adapter._config.model_copy(update={"keepalive_interval_sec": 0.4})
            fake.block_takeoff = fake.stale_ok_before_battery = True
            (await client.post(commands, json={"skill_name": "TAKEOFF", "params": {"altitude": 0.8}})).raise_for_status()
            await until(lambda: adapter.get_latest_state().status == "HOVERING" and key not in manual.active)
            assert adapter._io._connection().getsockname()[1] == source_port
            assert manual.history(key).commands[0].status == "SUCCEEDED"
            (await client.post(commands, json={"skill_name": "HOVER"})).raise_for_status()
            (await client.post(controls, json={"forward_mps": 0.2})).raise_for_status()
            await until(lambda: "rc 0 20 0 0" in fake.commands)
            assert fake.rc_sources[-1] == source_port and adapter.get_latest_state().status == "MANUAL"
            assert manual.history(key).commands[0].status == "PREEMPTED"
            assert fake.commands.count("stop") == 1
            battery_count = len(fake.battery_sources)
            (await client.post(controls, json={})).raise_for_status()
            await until(lambda: len(fake.battery_sources) >= battery_count + 2)
            assert fake.battery_sources[-2:] == [source_port, source_port]
            assert adapter.get_latest_state().status == "HOVERING"
            (await client.post(commands, json={"skill_name": "LAND"})).raise_for_status()
            await until(lambda: adapter.get_latest_state().status == "IDLE" and key not in manual.active)
