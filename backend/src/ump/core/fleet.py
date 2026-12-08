import hmac
import os
from dataclasses import replace
from typing import TYPE_CHECKING, Any, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel

from ump.core.models import DroneState
from ump.core.storage import AuthStatus, DroneConnection
from ump.interfaces import DronePlugin
from ump.interfaces.drone_plugin import L0_REQUIRED_SKILLS

if TYPE_CHECKING:
    from ump.main import Platform


class FleetConflict(RuntimeError):
    pass


class FleetDroneEntry(BaseModel):
    drone_id: str
    plugin_id: str
    config_summary: dict[str, Any]
    connection_status: Literal["CONNECTED", "DISCONNECTED", "OFFLINE"]
    auth_status: AuthStatus
    auth_method: str | None
    credential_hint: str | None
    auth_note: str | None
    updated_at: float | None
    authenticated_at: float | None
    activated: bool
    display_status: Literal["CONNECTED_INACTIVE", "ACTIVE_IDLE", "ACTIVE_FLYING", "OFFLINE", "FAULT", "REJECTED"]
    capabilities: list[str]
    payloads: list[str]
    manual_control_supported: bool
    single_command_supported: bool
    priority_land_supported: bool = False
    default_manual_takeoff_altitude_m: float = 2.5
    telemetry: DroneState | None


def _config_summary(config: dict[str, Any]) -> dict[str, Any]:
    summary = {key: config[key] for key in ("port", "baudrate") if type(config.get(key)) is int}
    if isinstance(base_url := config.get("base_url"), str):
        url = urlsplit(base_url)
        host = url.hostname
        if host:
            authority = f"[{host}]" if ":" in host else host
            try:
                port = url.port
            except ValueError:
                port = None
            summary["base_url"] = f"{url.scheme}://{authority}" + (f":{port}" if port else "")
    if isinstance(connection_url := config.get("connection_url"), str):
        scheme, _, address = connection_url.partition(":")
        if scheme in {"udpout", "udpin", "tcp", "tcpin", "udp"} and not any(c in address for c in "@/?#"):
            summary["connection_url"] = f"{scheme}:{address}"
        elif scheme == "serial":
            summary["connection_url"] = "serial"
    return summary


def is_flying(state: DroneState) -> bool:
    return state.status in {"EXECUTING", "HOVERING", "RTL", "MANUAL"} or state.pose.z > 0.05


class Fleet:
    def __init__(self, platform: "Platform") -> None:
        self.platform = platform
        self.adapters: dict[str, DronePlugin] = {}
        self.secret = os.environ.get("UMP_FLEET_AUTH_SECRET") or None

    def require_ids(self, drone_ids: list[str]) -> set[str]:
        ids = set(drone_ids)
        if not ids:
            raise ValueError("至少指定一架无人机")
        if missing := ids - self.platform.connections.keys():
            raise KeyError(f"无人机未登记：{', '.join(sorted(missing))}")
        return ids

    def status(self, adapter: DronePlugin) -> DroneState:
        state = adapter.get_latest_state()
        if self.platform.clock.now() - state.last_heartbeat_ts > self.platform.config.world.heartbeat_timeout_sec:
            return state.model_copy(update={"status": "OFFLINE"})
        return state

    def require_stationary(self, ids: set[str]) -> None:
        platform = self.platform
        assigned = set(platform.runs[platform.active_run_id].mission.assigned_drone_ids) if platform.running else set()
        for key in sorted(ids):
            adapter = self.adapters.get(key)
            state = self.status(adapter) if adapter is not None else None
            if key in assigned or platform.manual.is_busy(key) or (
                state is not None and (is_flying(state) or state.active_cmd_id is not None)
            ):
                raise FleetConflict(f"{key} 正在执行任务、飞行或接受手动控制")

    def verify(self, adapter: DronePlugin | None) -> bool:
        if adapter is None or self.status(adapter).status in {"OFFLINE", "FAULT"}:
            return False
        capabilities, _ = adapter.get_capabilities()
        return set(L0_REQUIRED_SKILLS).issubset(capabilities)

    def authenticate_connection(
        self, entry: DroneConnection, *, method: str, note: str | None, authenticated: bool,
        status: AuthStatus = "REJECTED", used_secret: bool = False,
    ) -> DroneConnection:
        now = self.platform.clock.now()
        return replace(
            entry, auth_status="AUTHENTICATED" if authenticated else status,
            auth_method=method, auth_note=note, auth_token="shared-secret" if authenticated and used_secret else None,
            authenticated_at=now if authenticated else None,
            auth_updated_at=now, activated=entry.activated and authenticated,
        )

    async def register_auth(
        self, drone_ids: list[str], *, action: Literal["approve", "reject", "revoke"],
        method: str, credential: str | None, note: str | None,
    ) -> list[FleetDroneEntry]:
        ids = self.require_ids(drone_ids)
        platform = self.platform
        credential_ok = (
            hmac.compare_digest(self.secret.encode(), (credential or "").encode())
            if self.secret is not None else credential is None or bool(credential.strip())
        )
        for sensitive in (credential, self.secret):
            if sensitive:
                method = "[已隐藏]" if sensitive in method else method
                note = note.replace(sensitive, "[已隐藏]") if note is not None else None
        updates = {}
        for key in ids:
            approved = action == "approve" and credential_ok and self.verify(self.adapters.get(key))
            status = "PENDING" if action == "revoke" else "REJECTED"
            reason = None
            if action == "approve" and not approved:
                reason = "认证凭据无效" if not credential_ok else "适配器离线或能力自检失败"
            updates[key] = self.authenticate_connection(
                platform.connections[key], method=method, note=reason or note, authenticated=approved,
                status=status, used_secret=self.secret is not None,
            )
        disabling = ids if action != "approve" else {
            key for key in ids if platform.connections[key].activated and not updates[key].activated
        }
        self.require_stationary(disabling)
        await self._apply(updates)
        return await self.entries()

    async def activate(self, drone_ids: list[str], activated: bool) -> list[FleetDroneEntry]:
        ids = self.require_ids(drone_ids)
        platform = self.platform
        if activated:
            if platform.running:
                raise FleetConflict("任务运行期间暂不可激活无人机")
            for key in sorted(ids):
                if platform.connections[key].auth_status != "AUTHENTICATED":
                    raise FleetConflict(f"{key} 尚未认证")
                if not self.verify(self.adapters.get(key)):
                    raise FleetConflict(f"{key} 的适配器当前不可用")
        else:
            self.require_stationary(ids)
        await self._apply({key: replace(platform.connections[key], activated=activated) for key in ids})
        return await self.entries()

    async def _apply(self, updates: dict[str, DroneConnection]) -> None:
        platform = self.platform
        platform.storage.save_connections(updates)
        for key, entry in updates.items():
            old = platform.connections[key]
            if old.activated == entry.activated:
                continue
            adapter = self.adapters.get(key)
            if entry.activated and adapter is not None:
                await platform.world.admit_drone(self.status(adapter))
                platform._bind_adapter(adapter, platform.world)
                platform.drones[key] = adapter
            else:
                if adapter is not None:
                    platform._bind_adapter(adapter, None)
                await platform.world.remove_drones({key})
                platform.drones.pop(key, None)
        platform.connections.update(updates)

    async def disconnect(self, drone_ids: list[str]) -> list[FleetDroneEntry]:
        ids = self.require_ids(drone_ids)
        self.require_stationary(ids)
        platform = self.platform
        await platform._replace_connections(
            {key: value for key, value in platform.connections.items() if key not in ids},
            platform.frame, platform.world, force=set(),
        )
        platform.storage.save_connections({}, remove=ids)
        return await self.entries()

    async def entries(self) -> list[FleetDroneEntry]:
        platform = self.platform
        world = await platform.world.snapshot()
        result = []
        for key, entry in platform.connections.items():
            adapter = self.adapters.get(key)
            state = self.status(adapter) if adapter is not None else None
            connection = "DISCONNECTED" if state is None else "OFFLINE" if state.status == "OFFLINE" else "CONNECTED"
            display = "OFFLINE"
            if entry.auth_status == "REJECTED":
                display = "REJECTED"
            elif connection == "CONNECTED":
                if not entry.activated:
                    display = "CONNECTED_INACTIVE"
                elif state.status == "FAULT":
                    display = "FAULT"
                else:
                    display = "ACTIVE_FLYING" if is_flying(state) else "ACTIVE_IDLE"
            capabilities, payloads = adapter.get_capabilities() if adapter is not None else ([], [])
            result.append(FleetDroneEntry(
                drone_id=key, plugin_id=entry.plugin_id, config_summary=_config_summary(entry.config),
                connection_status=connection, auth_status=entry.auth_status, auth_method=entry.auth_method,
                credential_hint=entry.auth_token, auth_note=entry.auth_note, updated_at=entry.auth_updated_at,
                authenticated_at=entry.authenticated_at,
                activated=entry.activated, display_status=display, capabilities=capabilities, payloads=payloads,
                manual_control_supported=adapter is not None and adapter.supports_manual_control,
                single_command_supported=adapter is not None and (
                    adapter.supports_single_commands or adapter.supports_manual_control
                ),
                priority_land_supported=adapter is not None and adapter.supports_priority_land,
                default_manual_takeoff_altitude_m=(
                    adapter.default_manual_takeoff_altitude_m if adapter is not None else 2.5
                ),
                telemetry=world.drones.get(key) if entry.activated else None,
            ))
        return result
