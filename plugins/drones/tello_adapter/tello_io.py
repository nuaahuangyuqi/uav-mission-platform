import asyncio
import math
import socket
from dataclasses import dataclass

from ump.core.clock import ClockProvider


class TelloReplyError(OSError):
    pass


def listen_udp(port: int) -> socket.socket:
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.bind(("0.0.0.0", port))
        sock.setblocking(False)
        return sock
    except OSError:
        sock.close()
        raise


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
    def __init__(self, endpoint: tuple[str, int], clock: ClockProvider) -> None:
        self.endpoint = endpoint
        self.clock = clock
        self.last_sent = clock.now()
        self._lock = asyncio.Lock()
        self._socket: socket.socket | None = self._open()

    def _open(self) -> socket.socket:
        sock = listen_udp(0)
        try:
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

    async def request(self, message: str, timeout: float, *, idle_for: float = 0.0) -> None:
        async with self._lock:
            if self.clock.now() - self.last_sent < idle_for:
                return
            sock = self._connection()
            self._send(sock, message)
            try:
                async with asyncio.timeout(timeout / self.clock.time_scale()):
                    reply = await asyncio.get_running_loop().sock_recv(sock, 1024)
            except (TimeoutError, asyncio.CancelledError):
                # 回执不带 ID。保留旧端口直到新端口绑定，迟到的回执只能进旧端口。
                self._socket = None
                try:
                    self._socket = self._open()
                finally:
                    sock.close()
                raise
            text = reply.decode("ascii", errors="replace").strip().lower()
            if message == "battery?":
                if text.isascii() and text.isdecimal() and 0 <= int(text) <= 100:
                    return
            elif text == "ok":
                return
            raise TelloReplyError(f"Tello 拒绝 {message}：{text}")

    def close(self) -> None:
        if self._socket is not None:
            self._socket.close()
            self._socket = None
