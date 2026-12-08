import asyncio
import importlib
import socket
import subprocess
import sys
from contextlib import suppress
from hashlib import sha256
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from pymavlink.dialects.v20 import common as mav

from test_m24_px4_mavlink_adapter import FakePx4, adapter_class, execute
from test_m26_fleet_control import SimulatedDrone
from ump.core.models import FrameConfig
from ump.core.registry import PluginManifest
from ump.interfaces import DiscoveredDrone
from ump.main import app

ONBOARD = Path(__file__).resolve().parents[2] / "docs/onboard_ubuntu"
PIPE_PX4_SCRIPT = """
import asyncio
import hashlib
import os
import subprocess
import sys
sys.path.insert(0, sys.argv[1])
from test_m24_px4_mavlink_adapter import FakePx4

if sys.argv[2] != "-T":
    assert "PreferredAuthentications=password" in sys.argv
    assert os.environ["SSH_ASKPASS_REQUIRE"] == "force"
    askpass = [os.environ["SSH_ASKPASS"], "SSH password: "]
    supplied = subprocess.check_output(askpass).removesuffix(b"\\n")
    assert hashlib.sha256(supplied).hexdigest() == sys.argv[2]
    assert all(supplied not in item.encode() for item in [*sys.argv, *os.environ.values()])
    assert not subprocess.check_output(askpass)
else:
    assert "BatchMode=yes" in sys.argv

class PipePx4(FakePx4):
    def write(self, data):
        sys.stdout.buffer.write(data)

async def main():
    reader = asyncio.StreamReader()
    await asyncio.get_running_loop().connect_read_pipe(lambda: asyncio.StreamReaderProtocol(reader), sys.stdin.buffer)
    fake = PipePx4(airborne=False)
    task = asyncio.create_task(fake.run())
    try:
        while data := await reader.read(4096):
            fake.datagram_received(data, ('local', 0))
    finally:
        task.cancel()

asyncio.run(main())
"""


def px4_module(name: str):
    package = adapter_class().__module__.rpartition(".")[0]
    return importlib.import_module(f"{package}.{name}")


def test_ssh_connection_urls() -> None:
    config = px4_module("config")
    for url, expected in [
        ("ssh://user@192.168.1.50", ("user", "192.168.1.50", 22, "", None)),
        ("ssh://pilot@px4.local:2222/dev/ttyACM0?baud=921600", ("pilot", "px4.local", 2222, "/dev/ttyACM0", 921600)),
        ("ssh://user@[::1]/dev/serial/by-id/usb-PX4", ("user", "::1", 22, "/dev/serial/by-id/usb-PX4", None)),
    ]:
        assert config.parse_ssh_url(url) == config.SshConnection(*expected)
        assert config.split_connection_url(url) == ("ssh", url[6:], expected[2])
        assert config.Px4MavlinkConfig(connection_url=url).connection_url == url

    for address in [
        "192.168.1.50", "user:secret@host", "user@", "user@host:0", "user@host:",
        "user@host:65536", "user@host/tmp/tty", "user@host/dev/../etc", "user@host?baud=-1",
        "user@host?baud=57600&baud=115200", "user@host?bad=1", "user@host#extra",
        "user@-oProxyCommand", "user@host/dev/ttyACM0;id",
    ]:
        with pytest.raises(ValueError):
            config.split_connection_url(f"ssh://{address}")
        with pytest.raises(ValidationError):
            config.Px4MavlinkConfig(connection_url=f"ssh://{address}")


@pytest.mark.asyncio
async def test_ssh_flight_over_local_subprocess(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(px4_module("ssh_tunnel"), "SSH_COMMAND", (
        sys.executable, "-u", "-c", PIPE_PX4_SCRIPT, str(Path(__file__).resolve().parent),
    ))
    adapter = adapter_class()()
    settings = adapter.get_config_model()(
        connection_url="ssh://pilot@localhost/dev/ttyACM0?baud=921600", target_system=27,
        offboard_hz=50, command_timeout_sec=4, connect_timeout_sec=3,
    )
    await adapter.connect(settings, FrameConfig())
    process = adapter._link._ssh.process
    try:
        assert adapter.get_latest_state().battery_pct == 86
        takeoff = await execute(adapter, "ssh-takeoff", "TAKEOFF", {"altitude": 1.5})
        assert takeoff["status"] == "SUCCEEDED", takeoff
        goto = await execute(adapter, "ssh-goto", "GOTO", {"x": 1, "y": 1, "z": 1.5})
        assert goto["status"] == "SUCCEEDED", goto
        assert adapter.get_latest_state().pose.x == pytest.approx(1, abs=0.2)
    finally:
        await adapter.disconnect()
    assert process.returncode is not None


def test_fleet_ssh_password_is_used_once_and_not_saved(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("UMP_AUTO_CONNECT_SIM", "0")
    monkeypatch.setenv("UMP_CLOCK_MODE", "realtime")
    database = tmp_path / "fleet.db"
    monkeypatch.setenv("UMP_DB_PATH", str(database))
    monkeypatch.setenv("UMP_EXPERIMENTS_DIR", str(tmp_path / "runs"))
    password = " local test $密码 "
    monkeypatch.setattr(px4_module("ssh_tunnel"), "SSH_COMMAND", (
        sys.executable, "-u", "-c", PIPE_PX4_SCRIPT, str(Path(__file__).resolve().parent),
        sha256(password.encode()).hexdigest(),
    ))
    with TestClient(app) as client:
        entry, = [plugin for plugin in client.get("/api/plugins").json()["drone"]
                  if plugin["id"] == "px4_mavlink_adapter"]
        field = entry["config_json_schema"]["properties"]["ssh_password"]
        assert field["type"] == "string" and field["format"] == "password" and field["writeOnly"]
        path = "/api/fleet/connect"
        body = {
            "drone_ids": ["ssh_bench"], "plugin_id": entry["id"],
            "config": {"ssh_password": password, "connection_url": "udpout:127.0.0.1:14540"},
        }
        invalid = client.post(path, json=body)
        assert invalid.status_code == 422 and password not in invalid.text

        body["config"]["connection_url"] = "ssh://pilot@localhost"
        response = client.post(path, json=body).raise_for_status()
        connected, = response.json()
        assert connected["connection_status"] == "CONNECTED"
        assert "ssh_password" not in response.text
        platform = app.state.platform
        assert "ssh_password" not in platform.connections["ssh_bench"].config
        assert client.portal is not None
        saved = client.portal.call(platform.storage.load_connections)
        assert "ssh_password" not in saved["ssh_bench"].config


@pytest.mark.asyncio
async def test_ssh_passes_through_remote_serial_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(px4_module("ssh_tunnel"), "SSH_COMMAND", (
        sys.executable, "-c", "import sys; print('飞控串口权限不足：请加入 dialout', file=sys.stderr); sys.exit(1)",
    ))
    adapter = adapter_class()()
    settings = adapter.get_config_model()(connection_url="ssh://pilot@localhost")
    with pytest.raises(OSError, match="飞控串口权限不足：请加入 dialout"):
        await adapter.connect(settings, FrameConfig())
    assert adapter._link is None


class TcpPx4(FakePx4):
    def __init__(self, writer: asyncio.StreamWriter) -> None:
        super().__init__(airborne=False)
        self.writer = writer

    def write(self, data: bytes) -> None:
        self.writer.write(data)


def test_discovery_tcp_udp_and_fleet_connect(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("UMP_AUTO_CONNECT_SIM", "0")
    monkeypatch.setenv("UMP_CLOCK_MODE", "realtime")
    monkeypatch.setenv("UMP_DB_PATH", str(tmp_path / "fleet.db"))
    monkeypatch.setenv("UMP_EXPERIMENTS_DIR", str(tmp_path / "runs"))
    discovery = px4_module("discovery")

    async def neighbors() -> list[str]:
        return ["127.0.0.1"]

    monkeypatch.setattr(discovery, "arp_neighbors", neighbors)
    clients: set[asyncio.Task] = set()

    async def tcp_client(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        current = asyncio.current_task()
        assert current is not None
        clients.add(current)
        fake = TcpPx4(writer)
        task = asyncio.create_task(fake.run())
        try:
            while data := await reader.read(4096):
                fake.datagram_received(data, ("127.0.0.1", 0))
        finally:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
            writer.close()
            await writer.wait_closed()
            clients.discard(current)

    async def start_endpoints():
        server = await asyncio.start_server(tcp_client, "127.0.0.1", 5760)
        udp = FakePx4(airborne=True)
        udp.mav.srcSystem = 28
        wire, _ = await asyncio.get_running_loop().create_datagram_endpoint(
            lambda: udp, local_addr=("127.0.0.1", 14540),
        )
        active = asyncio.create_task(udp.run())

        async def broadcast() -> None:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                heartbeat = mav.MAVLink_heartbeat_message(
                    mav.MAV_TYPE_QUADROTOR, mav.MAV_AUTOPILOT_PX4, 0, 0, mav.MAV_STATE_ACTIVE, 3,
                ).pack(mav.MAVLink(None, srcSystem=29, srcComponent=1))
                while True:
                    sock.sendto(heartbeat, ("127.0.0.1", 14550))
                    await asyncio.sleep(0.05)

        return server, wire, active, asyncio.create_task(broadcast())

    async def stop_endpoints(server, wire, active, broadcast) -> None:
        server.close()
        await server.wait_closed()
        active.cancel()
        broadcast.cancel()
        for task in list(clients):
            task.cancel()
        await asyncio.gather(active, broadcast, *clients, return_exceptions=True)
        wire.close()

    class BrokenDiscovery(SimulatedDrone):
        @classmethod
        async def discover(cls, *, timeout_sec: float = 2.5) -> list[DiscoveredDrone]:
            raise RuntimeError("离线测试用发现故障")

    with TestClient(app) as client:
        app.state.platform.registry.register(PluginManifest(id="broken_discovery", category="drone"), BrokenDiscovery())
        assert client.portal is not None
        handles = client.portal.call(start_endpoints)
        try:
            found = client.post("/api/fleet/discover", json={"timeout_sec": 0.6}).raise_for_status().json()
            results = {drone["suggested_drone_id"]: drone for drone in found}
            tcp = results["px4_27"]
            assert tcp["plugin_id"] == "px4_mavlink_adapter" and tcp["plugin_name"]
            assert tcp["endpoint"] == "tcp:127.0.0.1:5760" and tcp["details"]["battery_pct"] == 86
            assert results["px4_28"]["endpoint"] == "udpout:127.0.0.1:14540"
            assert results["px4_29"]["endpoint"] == "udpin:0.0.0.0:14550"
            assert client.post("/api/fleet/discover", json={"plugin_ids": []}).json() == []
            connected, = client.post("/api/fleet/connect", json={"drones": [{
                "drone_id": "m27_bench", "plugin_id": tcp["plugin_id"], "config": tcp["config"],
            }]}).raise_for_status().json()
            assert connected["drone_id"] == "m27_bench" and connected["auth_status"] == "PENDING"
            assert not connected["activated"] and connected["connection_status"] == "CONNECTED"
            client.post("/api/fleet/disconnect", json={"drone_ids": ["m27_bench"]}).raise_for_status()
        finally:
            client.portal.call(stop_endpoints, *handles)


def test_onboard_script_syntax(tmp_path: Path) -> None:
    subprocess.run(["bash", "-n", ONBOARD / "wifi_roam_priority.sh"], check=True)
    subprocess.run([
        sys.executable, "-X", f"pycache_prefix={tmp_path}", "-m", "py_compile", ONBOARD / "px4_mavlink_onboard.py",
    ], check=True)
