#!/usr/bin/env python3
"""Ubuntu 机载串口与多客户端 MAVLink TCP 转发，广播只发送飞控心跳。"""

from __future__ import annotations

import argparse
import glob
import logging
import os
import select
import socket
import termios
import time
import tty
from contextlib import suppress
from dataclasses import dataclass, field
from typing import Iterator

DEVICES = ("/dev/serial/by-id/*PX4*", "/dev/ttyACM*", "/dev/ttyTHS*", "/dev/ttyUSB*")
BUFFER_LIMIT = 128 * 1024
LOG = logging.getLogger("ump-px4-mavlink")


@dataclass
class Client:
    incoming: bytearray = field(default_factory=bytearray)
    outgoing: bytearray = field(default_factory=bytearray)


def frames(buffer: bytearray) -> Iterator[bytes]:
    # TCP 可能拆帧，多客户端各自拼帧后再写串口，避免把两边的半帧交错发送。
    while buffer:
        marker = buffer[0]
        if marker not in (0xFD, 0xFE):
            del buffer[0]
            continue
        header_size = 10 if marker == 0xFD else 6
        if len(buffer) < header_size:
            return
        frame_size = header_size + buffer[1] + 2
        if marker == 0xFD and buffer[2] & 1:
            frame_size += 13
        if len(buffer) < frame_size:
            return
        yield bytes(buffer[:frame_size])
        del buffer[:frame_size]


def is_px4_heartbeat(frame: bytes) -> bool:
    if (frame[0] != 0xFD or frame[1] != 9 or frame[7:10] != b"\0\0\0"
            or frame[15] != 12):  # MAV_AUTOPILOT_PX4
        return False
    crc = 0xFFFF
    for byte in frame[1:19] + b"\x32":  # MAVLink HEARTBEAT CRC_EXTRA = 50
        mixed = byte ^ (crc & 0xFF)
        mixed = (mixed ^ (mixed << 4)) & 0xFF
        crc = (crc >> 8) ^ (mixed << 8) ^ (mixed << 3) ^ (mixed >> 4)
    return crc == int.from_bytes(frame[19:21], "little")


def open_serial(device: str, speed: int) -> tuple[int, str]:
    paths = [device] if device != "auto" else [path for pattern in DEVICES for path in sorted(glob.glob(pattern))]
    last_error = None
    for path in paths:
        try:
            fd = os.open(path, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
        except OSError as exc:
            last_error = exc
            continue
        try:
            tty.setraw(fd, termios.TCSANOW)
            settings = termios.tcgetattr(fd)
            settings[2] |= termios.CLOCAL | termios.CREAD
            settings[2] &= ~getattr(termios, "CRTSCTS", 0)
            settings[4] = settings[5] = speed
            termios.tcsetattr(fd, termios.TCSANOW, settings)
        except (OSError, termios.error) as exc:
            os.close(fd)
            last_error = exc
            continue
        return fd, path
    raise OSError(str(last_error) if last_error else "未检测到飞控串口")


def drop_client(clients: dict[socket.socket, Client], peer: socket.socket) -> None:
    peer.close()
    del clients[peer]


def relay(
    serial: int, server: socket.socket, broadcast: socket.socket, broadcast_port: int, broadcast_address: str,
) -> None:
    clients: dict[socket.socket, Client] = {}
    to_serial, serial_frames = bytearray(), bytearray()
    heartbeats: dict[int, bytes] = {}
    try:
        while True:
            readers = [server, serial, *clients]
            writers = ([serial] if to_serial else []) + [peer for peer, state in clients.items() if state.outgoing]
            readable, writable, _ = select.select(readers, writers, [])
            if server in readable:
                peer, _ = server.accept()
                peer.setblocking(False)
                peer.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                clients[peer] = Client(outgoing=bytearray(b"".join(heartbeats.values())))
            if serial in readable:
                data = os.read(serial, 4096)
                if not data:
                    raise OSError("飞控串口已断开")
                for peer, state in list(clients.items()):
                    state.outgoing.extend(data)
                    if len(state.outgoing) > BUFFER_LIMIT:
                        drop_client(clients, peer)
                serial_frames.extend(data)
                for frame in frames(serial_frames):
                    if is_px4_heartbeat(frame):
                        heartbeats[frame[5]] = frame
                        if broadcast_port:
                            # 切换 Wi-Fi 时可能暂时无路由。下次收到心跳会重新广播。
                            with suppress(OSError):
                                broadcast.sendto(frame, (broadcast_address, broadcast_port))
            for peer in clients.keys() & set(readable):
                state = clients[peer]
                try:
                    data = peer.recv(4096)
                except BlockingIOError:
                    continue
                except OSError:
                    data = b""
                if not data:
                    drop_client(clients, peer)
                    continue
                state.incoming.extend(data)
                for frame in frames(state.incoming):
                    if len(to_serial) + len(frame) > BUFFER_LIMIT:
                        drop_client(clients, peer)
                        break
                    to_serial.extend(frame)
            if serial in writable:
                with suppress(BlockingIOError):
                    del to_serial[:os.write(serial, to_serial)]
            for peer in clients.keys() & set(writable):
                outgoing = clients[peer].outgoing
                try:
                    del outgoing[:peer.send(outgoing)]
                except BlockingIOError:
                    continue
                except OSError:
                    drop_client(clients, peer)
    finally:
        for peer in clients:
            peer.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--device", default="auto")
    parser.add_argument("--baud", type=int, default=921600)
    parser.add_argument("--tcp-port", type=int, default=5760)
    parser.add_argument("--broadcast-port", type=int, default=14550, help="设为 0 可关闭广播")
    parser.add_argument("--broadcast-address", default="255.255.255.255")
    args = parser.parse_args()
    speed = getattr(termios, f"B{args.baud}", None)
    if speed is None:
        parser.error(f"系统不支持串口波特率 {args.baud}")
    if not (1 <= args.tcp_port <= 65535 and 0 <= args.broadcast_port <= 65535):
        parser.error("TCP 或广播端口超出范围")

    logging.basicConfig(level=logging.INFO, format="%(message)s")
    with socket.socket() as server, socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as broadcast:
        server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        server.bind(("0.0.0.0", args.tcp_port))
        server.listen()
        broadcast.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        broadcast.setblocking(False)
        LOG.info("MAVLink TCP 监听 0.0.0.0:%s", args.tcp_port)
        previous_error = ""
        while True:
            try:
                serial, device = open_serial(args.device, speed)
            except OSError as exc:
                if str(exc) != previous_error:
                    LOG.warning("等待飞控串口（请检查设备和 dialout 权限）：%s", exc)
                    previous_error = str(exc)
                time.sleep(1)
                continue
            previous_error = ""
            LOG.info("串口已连接：%s @ %s", device, args.baud)
            try:
                relay(serial, server, broadcast, args.broadcast_port, args.broadcast_address)
            except OSError as exc:
                LOG.warning("串口或转发断开，将重新连接：%s", exc)
                time.sleep(1)
            finally:
                os.close(serial)


if __name__ == "__main__":
    main()
