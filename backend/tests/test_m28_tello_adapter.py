import asyncio
import importlib
import math
import socket
import sys
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from typing import Any

import httpx
import pytest

from ump.core.clock import ClockProvider, MonotonicClock
from ump.core.models import FleetTransform, FrameConfig
from ump.core.registry import PluginRegistry
from ump.interfaces import DronePlugin, L0_REQUIRED_SKILLS
from ump.main import app

PLUGIN = Path(__file__).resolve().parents[2] / "plugins/drones/tello_adapter"
pytestmark = pytest.mark.asyncio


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
        self.position = [0.0, 0.0, 0.0]
        self.yaw = 0
        self.silent = False
        self.block_go = False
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
        if self.peer is not None:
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
        if self.silent or message.startswith("rc "):
            return
        if message == "command":
            self.peer = addr[0]
            self.emit()
        elif message == "takeoff":
            self.position[2] = 0.8
            self.emit()
        elif message == "land":
            self.position[2] = 0.0
            self.emit()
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
            if self.go_reply is not None:
                # 旧 go 回执在新 stop 回执之前到达，不能被当成刹停回执。
                self.transport.sendto(b"ok", self.go_reply)
            if self.pause_stop:
                self.stop_reply = addr
                return
        elif message.startswith(("cw ", "ccw ")):
            angle = int(message.split()[1])
            self.yaw = (self.yaw + (angle if message.startswith("cw ") else -angle) + 180) % 360 - 180
        self.transport.sendto(b"85" if message == "battery?" else b"ok", addr)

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


async def test_discovery_timeout_and_occupied_link(monkeypatch: pytest.MonkeyPatch) -> None:
    adapter_type = adapter_class()
    implementation = module("plugin")
    monkeypatch.setenv("UMP_TELLO_DISCOVER_HOST", "127.0.0.1")
    clock = MonotonicClock()
    async with udp_tello(clock) as (fake, port):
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
            commands = fake.commands.copy()
            assert await adapter_type.discover(timeout_sec=0.05) == []
            assert fake.commands == commands
        finally:
            await drone.disconnect()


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
            assert fake.go_reply != fake.stop_reply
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


async def test_video_pipeline_and_missing_decoder(monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    implementation = module("plugin")
    monkeypatch.setattr(implementation, "find_ffmpeg", lambda: None)
    clock = MonotonicClock()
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
            return await spawn(sys.executable, "-u", "-c", decoder, **options)

        monkeypatch.setattr(implementation, "find_ffmpeg", lambda: "ffmpeg")
        monkeypatch.setattr(asyncio, "create_subprocess_exec", start_decoder)
        await drone.connect(config, FrameConfig())
        process = drone._video._process
        try:
            assert "streamon" in fake.commands and "rgb_camera" in drone.get_capabilities()[1]
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as video_source:
                video_source.sendto(bytes.fromhex("0000000165"), ("127.0.0.1", config.video_port))
            await until(lambda: drone._video.latest == b"\xff\xd8b\xff\xd9")
            assert await drone.fetch_camera_frame("rgb") == (b"\xff\xd8b\xff\xd9", "image/jpeg")
            assert await drone.fetch_camera_frame("depth") is None
            assert (await drone.fetch_camera_info())["width"] == 960
        finally:
            await drone.disconnect()
        assert process.returncode is not None and "streamoff" in fake.commands


async def test_discover_connect_and_activate_through_api(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("UMP_TELLO_DISCOVER_HOST", "127.0.0.1")
    monkeypatch.setenv("UMP_AUTO_CONNECT_SIM", "0")
    monkeypatch.setenv("UMP_CLOCK_MODE", "realtime")
    monkeypatch.setenv("UMP_DB_PATH", str(tmp_path / "fleet.db"))
    monkeypatch.setenv("UMP_EXPERIMENTS_DIR", str(tmp_path / "runs"))
    monkeypatch.delenv("UMP_FLEET_AUTH_SECRET", raising=False)
    monkeypatch.setattr(module("plugin"), "find_ffmpeg", lambda: None)
    async with udp_tello(MonotonicClock(), command_port=8889, state_port=8890), app.router.lifespan_context(app):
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
            response = await client.post("/api/fleet/connect", json={
                "drones": [{"drone_id": found["suggested_drone_id"], "plugin_id": found["plugin_id"], "config": found["config"]}],
                "auto_authenticate": True, "auto_activate": True, "frame": {"max_alt": 0.75},
            })
            drone, = response.raise_for_status().json()
            assert drone["auth_status"] == "AUTHENTICATED" and drone["activated"]
            assert drone["display_status"] == "ACTIVE_IDLE" and drone["manual_control_supported"]
            live, = (await client.get("/api/drones")).raise_for_status().json()
            assert live["drone_id"] == drone["drone_id"] and live["battery_pct"] == 85

            # 一键接入须把平台场地限高传给在地面自主起飞的适配器。
            adapter = app.state.platform.drones[drone["drone_id"]]
            result = await adapter.execute_skill("low-ceiling", "TAKEOFF", {"altitude": 0.7}, ignore_progress)
            assert result["status"] == "FAILED" and "原生起飞高度" in result["error"]
