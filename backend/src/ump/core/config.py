"""平台配置的文件加载、环境变量覆盖与超时解析。"""

import os
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError

ROOT = Path(__file__).resolve().parents[4]
_ENV_FIELDS = {
    ("platform", "clock_mode"): "UMP_CLOCK_MODE",
    ("platform", "log_level"): "UMP_LOG_LEVEL",
    ("platform", "auto_connect_sim"): "UMP_AUTO_CONNECT_SIM",
    ("platform", "sim_base_url"): "UMP_SIM_BASE_URL",
    ("platform", "sim_plugin_id"): "UMP_SIM_PLUGIN_ID",
    ("platform", "default_drones"): "UMP_DEFAULT_DRONES",
    ("platform", "plugins_dir"): "UMP_PLUGINS_DIR",
    ("platform", "experiments_dir"): "UMP_EXPERIMENTS_DIR",
    ("platform", "db_path"): "UMP_DB_PATH",
    ("platform", "maps_dir"): "UMP_MAPS_DIR",
    ("platform", "cors_origins"): "UMP_CORS_ORIGINS",
    ("scheduler", "plan_timeout_sec"): "UMP_PLAN_TIMEOUT_SEC",
    ("scheduler", "replan_timeout_sec"): "UMP_REPLAN_TIMEOUT_SEC",
    ("scheduler", "replan_failure_policy"): "UMP_REPLAN_FAILURE_POLICY",
    ("scheduler", "cancel_timeout_sec"): "UMP_CANCEL_TIMEOUT_SEC",
    ("world", "heartbeat_timeout_sec"): "UMP_HEARTBEAT_TIMEOUT_SEC",
    ("world", "event_debounce_sec"): "UMP_EVENT_DEBOUNCE_SEC",
}
_CSV_ENV_VARS = {"UMP_DEFAULT_DRONES", "UMP_CORS_ORIGINS"}


class _ConfigModel(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False, extra="forbid")


class PlannerTimeoutOverride(_ConfigModel):
    plan_timeout_sec: float | None = Field(default=None, gt=0)
    replan_timeout_sec: float | None = Field(default=None, gt=0)
    http_timeout_sec: float | None = Field(default=None, gt=0)


class SchedulerConfig(_ConfigModel):
    plan_timeout_sec: float = Field(default=15.0, gt=0)
    replan_timeout_sec: float = Field(default=5.0, gt=0)
    replan_failure_policy: Literal["abort", "reject"] = "abort"
    tick_interval_sec: float = Field(default=0.2, gt=0)
    cancel_timeout_sec: float = Field(default=3.0, gt=0)
    stop_wait_timeout_sec: float = Field(default=6.0, gt=0)
    planner_timeouts: dict[str, PlannerTimeoutOverride] = Field(default_factory=dict)


class WorldConfig(_ConfigModel):
    heartbeat_timeout_sec: float = Field(default=3.0, gt=0)
    event_debounce_sec: float = Field(default=1.0, ge=0)


class PluginsConfig(_ConfigModel):
    http_planner_default_timeout_sec: float | None = Field(default=None, gt=0)


class PlatformConfig(_ConfigModel):
    clock_mode: Literal["sim", "realtime"] = "sim"
    log_level: str = "INFO"
    auto_connect_sim: bool = True
    sim_base_url: str = "http://127.0.0.1:9200"
    sim_plugin_id: str = "sim_drone_adapter"
    default_drones: list[str] = Field(default_factory=lambda: ["uav_1", "uav_2"])
    plugins_dir: str | None = None
    experiments_dir: str | None = None
    db_path: str | None = None
    maps_dir: str | None = None
    cors_origins: list[str] = Field(default_factory=lambda: ["http://localhost:5173", "http://127.0.0.1:5173"])


class SystemConfig(_ConfigModel):
    platform: PlatformConfig = Field(default_factory=PlatformConfig)
    scheduler: SchedulerConfig = Field(default_factory=SchedulerConfig)
    world: WorldConfig = Field(default_factory=WorldConfig)
    plugins: PluginsConfig = Field(default_factory=PluginsConfig)

    def resolve_planner_timeouts(self, planner_plugin_id: str) -> tuple[float, float]:
        override = self.scheduler.planner_timeouts.get(planner_plugin_id)
        plan = override.plan_timeout_sec if override is not None else None
        replan = override.replan_timeout_sec if override is not None else None
        return plan or self.scheduler.plan_timeout_sec, replan or self.scheduler.replan_timeout_sec

    def resolve_http_planner_timeout(self, planner_plugin_id: str, manifest_timeout_sec: float) -> float:
        override = self.scheduler.planner_timeouts.get(planner_plugin_id)
        if override is not None and override.http_timeout_sec is not None:
            return override.http_timeout_sec
        timeout = self.plugins.http_planner_default_timeout_sec or manifest_timeout_sec
        if override is not None and (override.plan_timeout_sec is not None or override.replan_timeout_sec is not None):
            # 调高某一阶段预算时，未显式指定的 HTTP 超时须覆盖两个阶段的生效预算。
            timeout = max(timeout, *self.resolve_planner_timeouts(planner_plugin_id))
        return timeout


def load_system_config(
    config_path: str | Path | None = None, *, root: Path | None = None,
) -> tuple[SystemConfig, Path | None]:
    specified = config_path if config_path is not None else os.getenv("UMP_CONFIG_PATH")
    path: Path | None
    if specified is not None:
        path = Path(specified).expanduser().resolve()
        if not path.is_file():
            raise FileNotFoundError(f"未找到 UMP 配置文件：{path}")
    else:
        default_path = (root if root is not None else ROOT) / "ump.yaml"
        path = default_path.resolve() if default_path.exists() else None

    data: dict[str, Any] = {}
    if path is not None:
        try:
            loaded = yaml.safe_load(path.read_text(encoding="utf-8"))
            if not isinstance(loaded, dict):
                raise ValueError("顶层须为键值映射")
            data = SystemConfig.model_validate(loaded).model_dump()
        except (yaml.YAMLError, ValueError) as exc:
            raise ValueError(f"{path} 配置无效：{exc}") from exc

    for (section, field), variable in _ENV_FIELDS.items():
        raw = os.getenv(variable)
        if raw is None:
            continue
        value: str | list[str] = raw
        if variable in _CSV_ENV_VARS:
            value = list(dict.fromkeys(part.strip() for part in raw.split(",") if part.strip()))
        elif variable == "UMP_AUTO_CONNECT_SIM":
            value = raw.strip()
        data.setdefault(section, {})[field] = value
    try:
        return SystemConfig.model_validate(data), path
    except ValidationError as exc:
        names = ", ".join(_ENV_FIELDS[tuple(error["loc"])] for error in exc.errors())
        raise ValueError(f"环境变量 {names} 配置无效：{exc}") from exc
