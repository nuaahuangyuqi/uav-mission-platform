import asyncio
import re
import socket
from collections import Counter
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from ipaddress import IPv4Address

from pymavlink.dialects.v20 import common as mav

from ump.interfaces import DiscoveredDrone

UDP_PORTS = (14550, 14540)
UDP_PROBE_PORT = 14540
TCP_PORT = 5760
TCP_PROBE_TIMEOUT = 0.4
MAX_NEIGHBORS = 48


@dataclass
class FlightInfo:
    armed: bool | None = None
    battery_pct: int | None = None


class Probe:
    def __init__(self, ip: str, endpoint: str, priority: int) -> None:
        self.ip, self.endpoint, self.priority = ip, endpoint, priority
        self.parser = mav.MAVLink(None)
        self.parser.robust_parsing = True
        self.systems: dict[int, FlightInfo] = {}

    def feed(self, data: bytes, on_heartbeat: Callable[[str], None] | None = None) -> None:
        for message in self.parser.parse_buffer(data) or ():
            sysid = message.get_srcSystem()
            if not sysid:
                continue
            if isinstance(message, mav.MAVLink_heartbeat_message) and message.autopilot == mav.MAV_AUTOPILOT_PX4:
                info = self.systems.setdefault(sysid, FlightInfo())
                info.armed = bool(message.base_mode & mav.MAV_MODE_FLAG_SAFETY_ARMED)
                if on_heartbeat is not None:
                    on_heartbeat(self.ip)
            if isinstance(message, mav.MAVLink_sys_status_message) and 0 <= message.battery_remaining <= 100:
                self.systems.setdefault(sysid, FlightInfo()).battery_pct = message.battery_remaining


async def arp_neighbors() -> list[str]:
    neighbors = ["127.0.0.1"]
    try:
        process = await asyncio.create_subprocess_exec(
            "arp", "-an", stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
        )
    except FileNotFoundError:
        return neighbors
    try:
        stdout, _ = await process.communicate()
    finally:
        if process.returncode is None:
            with suppress(ProcessLookupError):
                process.kill()
            await process.wait()

    for line in stdout.decode(errors="replace").splitlines():
        match = re.search(r"\(([\d.]+)\) at ([0-9a-f:]+)", line, re.IGNORECASE)
        if match is None:
            continue
        ip = IPv4Address(match[1])
        # 同时排除组播/广播 MAC 与未完成的 ARP 记录。
        mac = match[2].split(":")
        if len(mac) != 6 or int(mac[0], 16) & 1:
            continue
        if not (ip.is_unspecified or ip.is_multicast or ip.is_reserved) and str(ip) not in neighbors:
            neighbors.append(str(ip))
            if len(neighbors) >= MAX_NEIGHBORS + 1:
                break
    return neighbors


async def probe_tcp(probe: Probe, heartbeat: bytes) -> None:
    writer = None
    try:
        async with asyncio.timeout(TCP_PROBE_TIMEOUT):
            reader, writer = await asyncio.open_connection(probe.ip, TCP_PORT)
            writer.write(heartbeat)
            await writer.drain()
            while data := await reader.read(4096):
                probe.feed(data)
                if any(info.armed is not None and info.battery_pct is not None for info in probe.systems.values()):
                    break
    except OSError:
        return
    finally:
        if writer is not None:
            writer.close()
            with suppress(OSError):
                await writer.wait_closed()


async def probe_udp(probe: Probe, heartbeat: bytes) -> None:
    loop = asyncio.get_running_loop()
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.setblocking(False)
        try:
            await loop.sock_sendto(sock, heartbeat, (probe.ip, UDP_PROBE_PORT))
            while True:
                data, sender = await loop.sock_recvfrom(sock, 65535)
                if sender[0] == probe.ip:
                    probe.feed(data)
        except OSError:
            return


async def listen_udp(port: int, probes: list[Probe], on_heartbeat: Callable[[str], None]) -> None:
    loop = asyncio.get_running_loop()
    sources: dict[tuple[str, int], Probe] = {}
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            if hasattr(socket, "SO_REUSEPORT"):
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
            sock.bind(("0.0.0.0", port))
        except OSError:
            return  # 当前接口或端口不可用，其余端口和主动探测继续。
        sock.setblocking(False)
        while True:
            data, sender = await loop.sock_recvfrom(sock, 65535)
            probe = sources.get(sender)
            if probe is None:
                probe = sources[sender] = Probe(sender[0], f"udpin:0.0.0.0:{port}", 2)
                probes.append(probe)
            probe.feed(data, on_heartbeat)


def discovered_drones(probes: list[Probe]) -> list[DiscoveredDrone]:
    by_aircraft: dict[tuple[str, int], tuple[Probe, FlightInfo]] = {}
    endpoints: set[str] = set()
    # 同一架飞控优先用已验证的 TCP 转发，再用有回包的 UDP，最后才是固定端口监听。
    for probe in sorted(probes, key=lambda p: (p.priority, p.ip, p.endpoint)):
        for sysid, info in sorted(probe.systems.items()):
            key = probe.ip, sysid
            if info.armed is None:
                continue
            if key in by_aircraft:
                preferred = by_aircraft[key][1]
                if preferred.battery_pct is None:
                    preferred.battery_pct = info.battery_pct
            elif probe.endpoint not in endpoints:
                by_aircraft[key] = probe, info
                endpoints.add(probe.endpoint)

    duplicates = Counter(sysid for _, sysid in by_aircraft)
    discovered = []
    for (ip, sysid), (probe, info) in by_aircraft.items():
        drone_id = f"px4_{sysid}"
        if duplicates[sysid] > 1:
            drone_id += "_" + ip.replace(".", "_")
        protocol = probe.endpoint.partition(":")[0].upper()
        armed = "已解锁" if info.armed else "未解锁"
        summary = f"PX4 SYS_ID={sysid} · {protocol} · {armed}"
        if info.battery_pct is not None:
            summary += f" · 电量 {info.battery_pct}%"
        discovered.append(DiscoveredDrone(
            plugin_id="px4_mavlink_adapter", suggested_drone_id=drone_id, endpoint=probe.endpoint,
            config={"connection_url": probe.endpoint, "target_system": sysid}, summary=summary,
            details={"ip": ip, "sysid": sysid, "armed": info.armed, "battery_pct": info.battery_pct},
        ))
    return discovered


async def discover_px4(timeout_sec: float) -> list[DiscoveredDrone]:
    parser = mav.MAVLink(None, srcSystem=255, srcComponent=mav.MAV_COMP_ID_MISSIONPLANNER)
    heartbeat = mav.MAVLink_heartbeat_message(
        mav.MAV_TYPE_GCS, mav.MAV_AUTOPILOT_INVALID, 0, 0, mav.MAV_STATE_ACTIVE, 3,
    ).pack(parser)
    probes: list[Probe] = []
    tcp_targets: dict[str, tuple[Probe, asyncio.Task[None]]] = {}
    announced_targets: set[str] = set()
    try:
        async with asyncio.timeout(timeout_sec):
            async with asyncio.TaskGroup() as tasks:
                def start_tcp(ip: str, *, announced: bool = False) -> None:
                    if ip in tcp_targets:
                        previous, task = tcp_targets[ip]
                        if not announced or ip in announced_targets or not task.done() or any(
                            info.armed is not None for info in previous.systems.values()
                        ):
                            return
                    elif len(tcp_targets) >= 2 * MAX_NEIGHBORS + 1:
                        return
                    # 邻居探测可能早于转发器收到首份心跳，广播到达后可再验证一次 TCP。
                    if announced:
                        announced_targets.add(ip)
                    probe = Probe(ip, f"tcp:{ip}:{TCP_PORT}", 0)
                    probes.append(probe)
                    tcp_targets[ip] = probe, tasks.create_task(probe_tcp(probe, heartbeat))

                def on_heartbeat(ip: str) -> None:
                    start_tcp(ip, announced=True)

                for port in UDP_PORTS:
                    tasks.create_task(listen_udp(port, probes, on_heartbeat))
                for ip in await arp_neighbors():
                    start_tcp(ip)
                    probe = Probe(ip, f"udpout:{ip}:{UDP_PROBE_PORT}", 1)
                    probes.append(probe)
                    tasks.create_task(probe_udp(probe, heartbeat))
    except TimeoutError:
        pass  # 局域网监听窗口已结束，返回已验证的端点。
    return discovered_drones(probes)
