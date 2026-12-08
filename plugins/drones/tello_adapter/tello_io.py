import asyncio
import math
import socket
import subprocess
import sys
from dataclasses import dataclass
from ipaddress import IPv4Address, IPv4Interface

from ump.core.clock import ClockProvider

from .config import DEFAULT_HOST

MACOS_IP_BOUND_IF = 25


class TelloReplyError(OSError):
    pass


def direct_interface(interfaces: str, host: str) -> str | None:
    target = IPv4Address(host)
    name = ""
    direct = False
    for line in interfaces.splitlines():
        if line and not line[0].isspace():
            name, _, header = line.partition(":")
            flags = header.partition("<")[2].partition(">")[0].split(",")
            direct = "UP" in flags and "BROADCAST" in flags and "POINTOPOINT" not in flags
            continue
        parts = line.split()
        if direct and len(parts) >= 4 and parts[0] == "inet" and parts[2] == "netmask":
            mask = IPv4Address(int(parts[3], 16))
            if target in IPv4Interface(f"{parts[1]}/{mask}").network:
                return name
    return None


async def tello_wifi_interface(host: str) -> int | None:
    if sys.platform != "darwin" or host != DEFAULT_HOST:
        return None
    result = await asyncio.to_thread(
        subprocess.run, ["/sbin/ifconfig", "-a", "inet"], capture_output=True, text=True,
    )
    if result.returncode != 0:
        raise OSError("无法读取 Mac 的 IPv4 网卡配置")
    if (name := direct_interface(result.stdout, host)) is None:
        raise OSError("Mac 尚未加入 Tello 所在网段，请连接 TELLO-XXXXXX Wi-Fi 后重试")
    return socket.if_nametoindex(name)


def listen_udp(port: int) -> socket.socket:
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.bind(("0.0.0.0", port))
        sock.setblocking(False)
        return sock
    except OSError:
        sock.close()
        raise


async def receive_udp(sock: socket.socket, size: int) -> tuple[bytes, tuple[str, int]]:
    loop = asyncio.get_running_loop()
    fd = sock.fileno()
    while True:
        ready = loop.create_future()

        def readable() -> None:
            if not ready.done():
                ready.set_result(None)

        # Uvicorn 默认可能使用 uvloop，其 sock_recvfrom() 未实现。
        loop.add_reader(fd, readable)
        try:
            await ready
            return sock.recvfrom(size)
        except BlockingIOError:
            continue
        finally:
            loop.remove_reader(fd)


@dataclass(frozen=True)
class Telemetry:
    yaw: float
    pitch: float | None
    roll: float | None
    forward: float | None
    left: float | None
    up: float | None
    altitude: float
    height: float | None
    battery: float

    @classmethod
    def parse(cls, packet: bytes) -> "Telemetry | None":
        fields = dict(field.split(":", 1) for field in packet.decode("ascii", errors="replace").split(";") if ":" in field)

        def number(key: str) -> float | None:
            try:
                value = float(fields[key])
            except (KeyError, ValueError):
                return None
            return value if math.isfinite(value) else None

        def speed(key: str) -> float | None:
            value = number(key)
            return value / 10 if value is not None and abs(value) <= 50 else None

        yaw, battery = number("yaw"), number("bat")
        if yaw is None or not -180 <= yaw <= 180 or battery is None or not 0 <= battery <= 100:
            return None
        tof, height = number("tof"), number("h")
        # ToF 无有效回波时会报 0、负值或超出量程的数（例如 65535）。
        altitude_cm = tof if tof is not None and 0 < tof <= 800 else height
        if altitude_cm is None or not 0 <= altitude_cm <= 10_000:
            return None
        return cls(
            yaw, number("pitch"), number("roll"), speed("vgx"), speed("vgy"), speed("vgz"),
            altitude_cm / 100, height / 100 if height is not None and 0 <= height <= 10_000 else None, battery,
        )

    @property
    def stopped(self) -> bool:
        return all(value is not None and abs(value) <= 0.1 for value in (self.forward, self.left, self.up))


class TelloIO:
    def __init__(
        self, endpoint: tuple[str, int], clock: ClockProvider, *, interface: int | None = None, source_port: int = 0,
    ) -> None:
        self.endpoint = endpoint
        self.clock = clock
        self.last_sent = clock.now()
        self._interface = interface
        self._lock = asyncio.Lock()
        self._socket: socket.socket | None = self._open(source_port)
        self._stale_reply = False

    def _open(self, source_port: int = 0) -> socket.socket:
        sock = listen_udp(source_port)
        try:
            if self._interface is not None:
                # 只限定这条 UDP 链路，避免 VPN 把直连飞机的流量送进隧道。
                sock.setsockopt(socket.IPPROTO_IP, MACOS_IP_BOUND_IF, self._interface)
            sock.connect(self.endpoint)
            return sock
        except OSError:
            sock.close()
            raise

    def _connection(self) -> socket.socket:
        if self._socket is None:
            raise OSError("Tello 控制通道已关闭")
        return self._socket

    def _send(self, sock: socket.socket, message: str) -> None:
        sock.send(message.encode("ascii"))
        self.last_sent = self.clock.now()

    def send_rc(self, left_right: int, forward_back: int, up_down: int, yaw: int) -> None:
        self._send(self._connection(), f"rc {left_right} {forward_back} {up_down} {yaw}")

    @staticmethod
    def _drain_replies(sock: socket.socket) -> None:
        while True:
            try:
                sock.recv(1024)
            except BlockingIOError:
                return

    async def _exchange(self, sock: socket.socket, message: str, timeout: float) -> None:
        battery_query = message == "battery?"
        self._send(sock, message)
        try:
            async with asyncio.timeout(timeout / self.clock.time_scale()):
                while True:
                    reply, _ = await receive_udp(sock, 1024)
                    value = reply.decode("ascii", errors="replace").strip().lower()
                    battery = value.isascii() and value.isdecimal() and len(value) <= 3 and int(value) <= 100
                    if battery_query and battery:
                        self._stale_reply = False
                        return
                    if not battery_query and value == "ok":
                        return
                    if (battery_query and value == "ok") or (not battery_query and battery):
                        continue
                    raise TelloReplyError(f"Tello 拒绝 {message}：{value}")
        except (TimeoutError, asyncio.CancelledError):
            if not battery_query:
                self._stale_reply = True
            raise

    async def request(self, message: str, timeout: float, *, idle_for: float = 0.0, priority: bool = False) -> bool:
        async with self._lock:
            if self.clock.now() - self.last_sent < idle_for:
                return False
            sock = self._connection()
            self._drain_replies(sock)
            if message != "battery?" and self._stale_reply and not priority:
                # 动作 ACK 没有 ID，先用数值回包隔开迟到的 ok。优先降落由遥测确认。
                await self._exchange(sock, "battery?", 0.8)
                self._drain_replies(sock)
            await self._exchange(sock, message, timeout)
            return True

    def close(self) -> None:
        if self._socket is not None:
            self._socket.close()
            self._socket = None
