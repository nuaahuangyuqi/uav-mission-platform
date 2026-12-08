"""经 ssh 交给 Ubuntu 系统 Python 执行的标准库串口桥。"""

from __future__ import annotations

import glob
import os
import select
import sys
import termios
import time
import tty

DEVICES = (
    "/dev/serial/by-id/*PX4*", "/dev/serial/by-id/*Cube*", "/dev/serial/by-id/*FMU*",
    "/dev/serial/by-id/*Ardu*", "/dev/ttyACM*", "/dev/ttyTHS*", "/dev/ttyUSB*",
)
BAUD_RATES = (921600, 57600, 115200)


def open_raw(path: str, baud: int) -> int:
    speed = getattr(termios, f"B{baud}", None)
    if speed is None:
        raise ValueError(f"系统不支持串口波特率 {baud}")
    fd = os.open(path, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
    ready = False
    try:
        tty.setraw(fd, termios.TCSANOW)
        settings = termios.tcgetattr(fd)
        settings[2] |= termios.CLOCAL | termios.CREAD
        settings[2] &= ~getattr(termios, "CRTSCTS", 0)
        settings[4] = settings[5] = speed
        termios.tcsetattr(fd, termios.TCSANOW, settings)
        ready = True
        return fd
    finally:
        if not ready:
            os.close(fd)


def has_heartbeat(data: bytes) -> bool:
    # 心跳消息编号为 0，CRC_EXTRA 为 50。校验 CRC 以区分波特率不匹配时的噪声。
    for start, marker in enumerate(data):
        if marker != 0xFD or data[start + 1:start + 2] != b"\x09":
            continue
        frame = data[start:start + 21]
        if len(frame) != 21 or frame[7:10] != b"\0\0\0":
            continue
        crc = 0xFFFF
        for byte in frame[1:19] + b"\x32":
            mixed = byte ^ (crc & 0xFF)
            mixed = (mixed ^ (mixed << 4)) & 0xFF
            crc = (crc >> 8) ^ (mixed << 8) ^ (mixed << 3) ^ (mixed >> 4)
        if crc == int.from_bytes(frame[19:21], "little"):
            return True
    return False


def probe(ports: dict[int, str]) -> tuple[int, bytes] | None:
    buffers = {fd: b"" for fd in ports}
    deadline = time.monotonic() + 1.05
    while buffers and (remaining := deadline - time.monotonic()) > 0:
        readable, _, _ = select.select(list(buffers), [], [], remaining)
        for fd in readable:
            try:
                data = os.read(fd, 4096)
            except OSError:
                del buffers[fd]
                continue
            if not data:
                del buffers[fd]
                continue
            data = buffers[fd] + data
            if has_heartbeat(data):
                return fd, data
            buffers[fd] = data[-20:]
    return None


def find_serial(device: str, baud: int | None) -> tuple[int, bytes]:
    paths = [device] if device else [path for pattern in DEVICES for path in sorted(glob.glob(pattern))]
    # /dev/serial/by-id 与 tty 名称可能指向同一设备，避免同时改动同一个串口。
    unique_paths: dict[str, str] = {}
    for path in paths:
        unique_paths.setdefault(os.path.realpath(path), path)
    if device and baud is not None:
        return open_raw(device, baud), b""

    fallback = None
    permission_error = None
    for rate in (baud,) if baud is not None else BAUD_RATES:
        ports = {}
        keep = None
        try:
            for path in unique_paths.values():
                try:
                    fd = open_raw(path, rate)
                except PermissionError as exc:
                    permission_error = exc
                    continue
                except (OSError, termios.error):
                    continue
                ports[fd] = path
                if fallback is None:
                    fallback = path, rate
            found = probe(ports)
            if found is not None:
                keep, data = found
                return keep, data
        finally:
            for fd in ports:
                if fd != keep:
                    os.close(fd)
    if fallback is not None:
        return open_raw(*fallback), b""
    if permission_error is not None:
        raise permission_error
    raise OSError(f"未检测到可打开的飞控串口{f' {device}' if device else ''}")


def relay(fd: int, initial: bytes) -> None:
    to_local, to_serial = bytearray(initial), bytearray()
    os.set_blocking(1, False)
    while True:
        readers = ([0] if len(to_serial) < 65536 else []) + ([fd] if len(to_local) < 65536 else [])
        writers = ([1] if to_local else []) + ([fd] if to_serial else [])
        readable, writable, _ = select.select(readers, writers, [])
        for source in readable:
            data = os.read(source, 4096)
            if not data:
                if source == 0:
                    return
                raise OSError("飞控串口已断开")
            (to_serial if source == 0 else to_local).extend(data)
        for destination in writable:
            pending = to_local if destination == 1 else to_serial
            del pending[:os.write(destination, pending)]


def main() -> int:
    device, rate = sys.argv[1:]
    try:
        fd, initial = find_serial(device, int(rate) if rate else None)
        try:
            relay(fd, initial)
        finally:
            os.close(fd)
    except PermissionError as exc:
        print(f"飞控串口权限不足，请将 SSH 用户加入 dialout 并重新登录：{exc.filename}", file=sys.stderr)
        return 1
    except (OSError, termios.error, ValueError) as exc:
        print(f"飞控串口连接失败：{exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
