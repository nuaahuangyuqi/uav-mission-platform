import json
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from ump.core.models import ExternalMap, FleetTransform, parse_external_map
from ump.core.scheduler import SchedulerState

AuthStatus = Literal["PENDING", "AUTHENTICATED", "REJECTED"]


@dataclass
class DroneConnection:
    plugin_id: str
    config: dict[str, Any]
    auth_status: AuthStatus = "PENDING"
    auth_token: str | None = None
    auth_note: str | None = None
    authenticated_at: float | None = None
    activated: bool = False
    auth_method: str | None = None
    auth_updated_at: float | None = None


@dataclass
class RunSummary:
    run_id: str
    state: SchedulerState
    assigned_drones: list[str]
    failure_reason: str | None
    started_at: float
    finished_at: float


class PlatformStorage:
    def __init__(self, path: str | Path) -> None:
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(path)
        self._db.executescript("""
            CREATE TABLE IF NOT EXISTS maps (
                map_id TEXT PRIMARY KEY, raw_json TEXT NOT NULL,
                is_active INTEGER NOT NULL DEFAULT 0, fleet_transform_json TEXT
            );
            CREATE TABLE IF NOT EXISTS drone_connections (
                drone_id TEXT PRIMARY KEY, plugin_id TEXT NOT NULL, config_json TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS run_history (
                run_id TEXT PRIMARY KEY, state TEXT NOT NULL, assigned_drones_json TEXT NOT NULL,
                failure_reason TEXT, started_at REAL NOT NULL, finished_at REAL NOT NULL
            );
        """)
        columns = {row[1] for row in self._db.execute("PRAGMA table_info(drone_connections)")}
        with self._db:
            for name, definition in {
                "auth_status": "TEXT NOT NULL DEFAULT 'PENDING'",
                "auth_token": "TEXT",
                "auth_note": "TEXT",
                "authenticated_at": "REAL",
                "activated": "INTEGER NOT NULL DEFAULT 0",
                "auth_method": "TEXT",
                "auth_updated_at": "REAL",
            }.items():
                if name not in columns:
                    self._db.execute(f"ALTER TABLE drone_connections ADD COLUMN {name} {definition}")

    def close(self) -> None:
        self._db.close()

    def load_maps(self) -> list[tuple[ExternalMap, bool, FleetTransform | None]]:
        return [
            (parse_external_map(json.loads(raw), map_id=map_id), bool(active),
             FleetTransform.model_validate_json(transform) if transform is not None else None)
            for map_id, raw, active, transform in self._db.execute(
                "SELECT map_id, raw_json, is_active, fleet_transform_json FROM maps"
            )
        ]

    def save_map(self, external_map: ExternalMap, data: dict[str, Any]) -> None:
        with self._db:
            self._save_map_row(external_map, data)

    def _save_map_row(self, external_map: ExternalMap, data: dict[str, Any]) -> None:
        raw = json.dumps(data | {"map_id": external_map.map_id, "name": external_map.name})
        self._db.execute(
            "INSERT INTO maps (map_id, raw_json) VALUES (?, ?) "
            "ON CONFLICT(map_id) DO UPDATE SET raw_json = excluded.raw_json",
            (external_map.map_id, raw),
        )

    def activate_map(
        self, external_map: ExternalMap, transform: FleetTransform | None, *, data: dict[str, Any] | None = None,
    ) -> None:
        with self._db:
            if data is not None:
                self._save_map_row(external_map, data)
            else:
                # 静态地图首次激活时也要保存，重启才能恢复同一张活动地图。
                self._db.execute(
                    "INSERT OR IGNORE INTO maps (map_id, raw_json) VALUES (?, ?)",
                    (external_map.map_id, external_map.model_dump_json()),
                )
            self._db.execute("UPDATE maps SET is_active = 0 WHERE is_active = 1")
            self._db.execute(
                "UPDATE maps SET is_active = 1, fleet_transform_json = ? WHERE map_id = ?",
                (transform.model_dump_json() if transform is not None else None, external_map.map_id),
            )

    def load_connections(self) -> dict[str, DroneConnection]:
        return {
            drone_id: DroneConnection(plugin_id, json.loads(config), status, token, note, authenticated_at,
                                      bool(activated) and status == "AUTHENTICATED", method, updated_at)
            for drone_id, plugin_id, config, status, token, note, authenticated_at, activated, method, updated_at
            in self._db.execute(
                "SELECT drone_id, plugin_id, config_json, auth_status, auth_token, auth_note, "
                "authenticated_at, activated, auth_method, auth_updated_at FROM drone_connections"
            )
        }

    def save_connections(
        self, connections: dict[str, DroneConnection], *, replace: bool = False, clear_active_map: bool = False,
        remove: set[str] | None = None,
    ) -> None:
        with self._db:
            if replace:
                self._db.execute("DELETE FROM drone_connections")
            if remove:
                self._db.executemany("DELETE FROM drone_connections WHERE drone_id = ?", [(key,) for key in remove])
            self._db.executemany("""
                INSERT INTO drone_connections (drone_id, plugin_id, config_json, auth_status, auth_token,
                    auth_note, authenticated_at, activated, auth_method, auth_updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(drone_id) DO UPDATE SET plugin_id = excluded.plugin_id, config_json = excluded.config_json,
                    auth_status = excluded.auth_status, auth_token = excluded.auth_token, auth_note = excluded.auth_note,
                    authenticated_at = excluded.authenticated_at, activated = excluded.activated,
                    auth_method = excluded.auth_method, auth_updated_at = excluded.auth_updated_at
            """, [
                (key, entry.plugin_id, json.dumps(entry.config), entry.auth_status, entry.auth_token,
                 entry.auth_note, entry.authenticated_at, entry.activated, entry.auth_method, entry.auth_updated_at)
                for key, entry in connections.items()
            ])
            if clear_active_map:
                self._db.execute("UPDATE maps SET is_active = 0 WHERE is_active = 1")

    def save_run(self, summary: RunSummary) -> None:
        with self._db:
            self._db.execute(
                "INSERT INTO run_history VALUES (?, ?, ?, ?, ?, ?)",
                (summary.run_id, summary.state, json.dumps(summary.assigned_drones),
                 summary.failure_reason, summary.started_at, summary.finished_at),
            )

    def get_run(self, run_id: str) -> RunSummary | None:
        row = self._db.execute(
            "SELECT state, assigned_drones_json, failure_reason, started_at, finished_at "
            "FROM run_history WHERE run_id = ?", (run_id,),
        ).fetchone()
        if row is None:
            return None
        state, assigned, reason, started, finished = row
        return RunSummary(run_id, state, json.loads(assigned), reason, started, finished)
