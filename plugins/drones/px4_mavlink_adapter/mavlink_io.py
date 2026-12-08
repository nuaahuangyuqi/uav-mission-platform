import asyncio
import os
import socket
import termios
import tty
from collections.abc import Callable
from math import cos, nan, sin

from pymavlink.dialects.v20 import common as mav

from ump.core.models import PointENU

from .config import parse_ssh_url, split_connection_url
from .coords import enu_to_ned
from .ssh_tunnel import SshTunnel

Address = tuple[str, int]
Receive = Callable[[mav.MAVLink_message], bool]
POSITION_MASK = (
    mav.POSITION_TARGET_TYPEMASK_VX_IGNORE | mav.POSITION_TARGET_TYPEMASK_VY_IGNORE
    | mav.POSITION_TARGET_TYPEMASK_VZ_IGNORE | mav.POSITION_TARGET_TYPEMASK_AX_IGNORE | mav.POSITION_TARGET_TYPEMASK_AY_IGNORE
    | mav.POSITION_TARGET_TYPEMASK_AZ_IGNORE | mav.POSITION_TARGET_TYPEMASK_YAW_RATE_IGNORE
)
VELOCITY_MASK = (
    mav.POSITION_TARGET_TYPEMASK_X_IGNORE | mav.POSITION_TARGET_TYPEMASK_Y_IGNORE | mav.POSITION_TARGET_TYPEMASK_Z_IGNORE
    | mav.POSITION_TARGET_TYPEMASK_AX_IGNORE | mav.POSITION_TARGET_TYPEMASK_AY_IGNORE | mav.POSITION_TARGET_TYPEMASK_AZ_IGNORE
    | mav.POSITION_TARGET_TYPEMASK_YAW_IGNORE
)


def _open_serial(path: str, baud: int) -> int:
    speed = getattr(termios, f"B{baud}", None)
    if speed is None:
        raise ValueError(f"系统不支持串口波特率 {baud}")
    fd = os.open(path, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
    opened = False
    try:
        tty.setraw(fd, termios.TCSANOW)
        settings = termios.tcgetattr(fd)
        settings[2] |= termios.CLOCAL | termios.CREAD
        settings[2] &= ~getattr(termios, "CRTSCTS", 0)
        settings[4] = settings[5] = speed
        termios.tcsetattr(fd, termios.TCSANOW, settings)
        opened = True
        return fd
    finally:
        if not opened:
            os.close(fd)


class MavlinkIO:
    """用 pymavlink 编解码，所有在役描述符均设为非阻塞。"""

    def __init__(
        self, scheme: str, receive: Receive, lost: Callable[[OSError], None],
    ) -> None:
        self._loop = asyncio.get_running_loop()
        self._opened_at = self._loop.time()
        self._receive = receive
        self._lost = lost
        self._udp = scheme in {"udpin", "udpout"}
        self._socket: socket.socket | None = None
        self._fd: int | None = None
        self._ssh: SshTunnel | None = None
        self._peer: Address | None = None
        self._destination: Address | None = None
        self.mav = mav.MAVLink(self, srcSystem=255, srcComponent=mav.MAV_COMP_ID_MISSIONPLANNER)
        self.mav.robust_parsing = True

    @classmethod
    async def open(
        cls, url: str, receive: Receive, lost: Callable[[OSError], None], *, ssh_env: dict[str, str] | None = None,
    ) -> "MavlinkIO":
        if url.startswith("ssh://"):
            link = cls("ssh", receive, lost)
            link._ssh = await SshTunnel.open(parse_ssh_url(url), link._parse, lost, env=ssh_env)
            return link
        scheme, endpoint, number = split_connection_url(url)
        link = cls(scheme, receive, lost)
        ready = False
        try:
            if scheme == "serial":
                # open 使用 O_NONBLOCK，串口设置使用 TCSANOW，均无需等待载波或输出排空。
                link._fd = _open_serial(endpoint, number)
            else:
                kind = socket.SOCK_DGRAM if link._udp else socket.SOCK_STREAM
                addresses = await link._loop.getaddrinfo(endpoint, number, family=socket.AF_INET, type=kind)
                address = addresses[0][4]
                sock = link._socket = socket.socket(socket.AF_INET, kind)
                sock.setblocking(False)
                if scheme == "udpin":
                    sock.bind(address)
                elif scheme == "udpout":
                    sock.bind(("0.0.0.0", 0))
                    link._destination = address
                else:
                    await link._loop.sock_connect(sock, address)
                    sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                link._fd = sock.fileno()
            link._loop.add_reader(link._fd, link._read)
            ready = True
            return link
        finally:
            if not ready:
                link.close()

    def close(self) -> None:
        if self._ssh is not None:
            self._ssh.close()
        fd, sock = self._fd, self._socket
        self._fd = self._socket = None
        if fd is not None:
            self._loop.remove_reader(fd)
        if sock is not None:
            sock.close()
        elif fd is not None:
            os.close(fd)

    async def wait_closed(self) -> None:
        if self._ssh is not None:
            await self._ssh.wait_closed()

    def _parse(self, data: bytes, sender: Address | None = None) -> None:
        for message in self.mav.parse_buffer(data) or ():
            if self._receive(message) and sender is not None:
                self._peer = sender

    def _read(self) -> None:
        try:
            # 限制单次回调的读取量，避免突发遥测饿死设定点发送。
            for _ in range(16):
                sender = None
                if self._udp:
                    assert self._socket is not None
                    data, sender = self._socket.recvfrom(65535)
                    if self._peer is not None and sender != self._peer:
                        continue
                    if self._destination is not None and sender[0] != self._destination[0]:
                        continue
                elif self._socket is not None:
                    data = self._socket.recv(4096)
                    if not data:
                        raise OSError("PX4 已关闭 MAVLink TCP 连接")
                elif self._fd is not None:
                    data = os.read(self._fd, 4096)
                    if not data:
                        raise OSError("PX4 MAVLink 串口已断开")
                else:
                    return
                self._parse(data, sender)
        except BlockingIOError:
            return
        except OSError as exc:
            self.close()
            self._lost(exc)

    def write(self, data: bytes) -> None:
        if self._ssh is not None:
            self._ssh.write(data)
            return
        if self._fd is None:
            raise OSError("PX4 MAVLink 链路已关闭")
        if self._udp:
            destination = self._peer or self._destination
            if destination is not None:
                assert self._socket is not None
                self._socket.sendto(data, destination)
            return
        written = self._socket.send(data) if self._socket is not None else os.write(self._fd, data)
        if written != len(data):
            raise OSError("PX4 MAVLink 发送缓冲区不足")

    def heartbeat(self) -> None:
        self.mav.heartbeat_send(mav.MAV_TYPE_GCS, mav.MAV_AUTOPILOT_INVALID, 0, 0, mav.MAV_STATE_ACTIVE)

    def command(self, target: tuple[int, int], command: int, *params: float) -> None:
        system, component = target
        self.mav.command_long_send(system, component, command, 0, *params, *([0.0] * (7 - len(params))))

    def position(self, target: tuple[int, int], point: PointENU) -> None:
        system, component = target
        north, east, down, yaw = enu_to_ned(point)
        mask = POSITION_MASK if yaw is not None else POSITION_MASK | mav.POSITION_TARGET_TYPEMASK_YAW_IGNORE
        elapsed_ms = int((self._loop.time() - self._opened_at) * 1000) & 0xFFFFFFFF
        self.mav.set_position_target_local_ned_send(
            elapsed_ms, system, component, mav.MAV_FRAME_LOCAL_NED, mask,
            north, east, down, 0, 0, 0, 0, 0, 0, yaw if yaw is not None else nan, 0,
        )

    def velocity(
        self, target: tuple[int, int], yaw_ned: float,
        forward_mps: float, right_mps: float, up_mps: float, yaw_rate_rps: float,
    ) -> None:
        # 仅用航向旋转机体水平速度，俯仰和横滚不能把水平杆量耦合到升降轴。
        north = forward_mps * cos(yaw_ned) - right_mps * sin(yaw_ned)
        east = forward_mps * sin(yaw_ned) + right_mps * cos(yaw_ned)
        elapsed_ms = int((self._loop.time() - self._opened_at) * 1000) & 0xFFFFFFFF
        self.mav.set_position_target_local_ned_send(
            elapsed_ms, *target, mav.MAV_FRAME_LOCAL_NED, VELOCITY_MASK,
            0, 0, 0, north, east, -up_mps, 0, 0, 0, 0, yaw_rate_rps,
        )
