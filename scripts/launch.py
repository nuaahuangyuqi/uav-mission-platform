#!/opt/homebrew/Caskroom/miniforge/base/envs/ump/bin/python
"""UMP 平台一键启停脚本：按 launch.yaml 清理占用端口并选择性启停仿真、后端与前端。"""

from __future__ import annotations

import argparse
import fcntl
import json
import os
import re
import shlex
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from contextlib import ExitStack
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, BinaryIO

import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONFIG = REPO_ROOT / "launch.yaml"
LOG_DIR = REPO_ROOT / "experiments" / "logs"
SESSION_RETENTION = 10
SERVICE_ORDER = ("simulator", "backend", "frontend")
VALID_ACTIONS = {"start", "stop", "skip"}


@dataclass(frozen=True)
class ServiceSpec:
    name: str
    host: str
    port: int
    cmd: list[str]
    cwd: Path
    env: dict[str, str] = field(default_factory=dict)
    startup_timeout_sec: float = 15.0
    summary: str = ""


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="UMP 平台启停管理脚本（基于 launch.yaml）")
    parser.add_argument("-c", "--config", type=Path, default=DEFAULT_CONFIG, help="YAML 配置文件路径")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--only", help="临时仅启动指定模块（逗号分隔，如 frontend 或 simulator,backend）")
    group.add_argument("--stop", help="临时仅关闭指定模块（逗号分隔，或 all）")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--fg", action="store_true", help="临时使用前台模式运行")
    mode.add_argument("--bg", action="store_true", help="临时使用后台模式运行")
    parser.add_argument("--sim", choices=("pybullet", "simple"), help="临时覆盖仿真器类型")
    parser.add_argument("--preset", help="临时覆盖 PyBullet 场景预设名（同时切换为 pybullet）")
    parser.add_argument("--gui", dest="gui", action="store_true", default=None, help="临时开启 PyBullet GUI")
    parser.add_argument("--headless", dest="gui", action="store_false", help="临时使用 PyBullet 无头模式")
    parser.add_argument("--dry-run", action="store_true", help="仅打印计划动作与启动命令，不实际执行")
    return parser.parse_args()


def load_config(path: Path) -> dict[str, Any]:
    resolved = path if path.is_absolute() else (Path.cwd() / path)
    if not resolved.exists():
        raise SystemExit(f"[错误] 未找到配置文件：{resolved}")
    data = yaml.safe_load(resolved.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise SystemExit(f"[错误] 配置文件顶层须为键值映射：{resolved}")
    return data


def parse_service_list(raw: str) -> list[str]:
    if raw.strip().lower() == "all":
        return list(SERVICE_ORDER)
    names = [item.strip() for item in raw.split(",") if item.strip()]
    unknown = [name for name in names if name not in SERVICE_ORDER]
    if not names or unknown:
        raise SystemExit(f"[错误] 非法模块名：{', '.join(unknown) or raw}；可选：{', '.join(SERVICE_ORDER)} 或 all")
    return names


def resolve_actions(cfg: dict[str, Any], args: argparse.Namespace) -> dict[str, str]:
    if args.only:
        targets = set(parse_service_list(args.only))
        return {name: ("start" if name in targets else "skip") for name in SERVICE_ORDER}
    if args.stop:
        targets = set(parse_service_list(args.stop))
        return {name: ("stop" if name in targets else "skip") for name in SERVICE_ORDER}

    raw_services = cfg.get("services") or {}
    actions: dict[str, str] = {}
    for name in SERVICE_ORDER:
        action = str(raw_services.get(name, "skip")).strip().lower()
        if action not in VALID_ACTIONS:
            raise SystemExit(f"[错误] services.{name} 配置值 '{action}' 非法，仅支持 start | stop | skip")
        actions[name] = action
    return actions


def resolve_python(cfg: dict[str, Any]) -> str:
    python_bin = str(cfg.get("python_bin") or sys.executable)
    if not Path(python_bin).exists():
        raise SystemExit(f"[错误] 指定的 Python 解释器不存在：{python_bin}")
    return python_bin


def normalize_drones(raw: Any, default: list[str]) -> list[str]:
    if raw is None:
        return list(default)
    if isinstance(raw, str):
        drones = [item.strip() for item in raw.split(",") if item.strip()]
    elif isinstance(raw, list):
        drones = [str(item).strip() for item in raw if str(item).strip()]
    else:
        raise SystemExit(f"[错误] drones 配置格式错误：{raw!r}")
    if not drones or len(set(drones)) != len(drones):
        raise SystemExit(f"[错误] drones 须为非空且唯一的 ID 列表：{drones}")
    return drones


def build_simulator_spec(cfg: dict[str, Any], python_bin: str, args: argparse.Namespace) -> tuple[ServiceSpec, list[str]]:
    sim_cfg = cfg.get("simulator") or {}
    sim_type = args.sim or ("pybullet" if args.preset else str(sim_cfg.get("type", "pybullet")).strip().lower())
    host = str(sim_cfg.get("host", "127.0.0.1"))
    port = int(sim_cfg.get("port", 9200))
    timeout = float(sim_cfg.get("startup_timeout_sec", 30))

    if sim_type == "simple":
        simple = sim_cfg.get("simple") or {}
        drones = normalize_drones(simple.get("drones"), ["uav_1", "uav_2"])
        time_scale = float(simple.get("time_scale", 5.0))
        cmd = [
            python_bin, "-m", "sim_server",
            "--host", host,
            "--port", str(port),
            "--time-scale", str(time_scale),
            "--drones", ",".join(drones),
        ]
        if simple.get("initial_positions"):
            cmd += ["--initial-positions", json.dumps(simple["initial_positions"], ensure_ascii=False)]
        if simple.get("geofence_bounds") is not None:
            bounds = simple["geofence_bounds"]
            if not isinstance(bounds, list) or len(bounds) != 4:
                raise SystemExit("[错误] simulator.simple.geofence_bounds 须为 4 个数字 [min_x, min_y, max_x, max_y]")
            cmd += ["--geofence-bounds", *(str(v) for v in bounds)]
        if simple.get("max_altitude") is not None:
            cmd += ["--max-altitude", str(simple["max_altitude"])]
        summary = f"simple ({time_scale:g}x, drones={','.join(drones)})"
        return ServiceSpec("simulator", host, port, cmd, REPO_ROOT, startup_timeout_sec=timeout, summary=summary), drones

    if sim_type == "pybullet":
        pb_cfg = sim_cfg.get("pybullet") or {}
        presets = pb_cfg.get("presets") or {}
        preset_name = args.preset or str(pb_cfg.get("preset", "search"))
        if preset_name not in presets:
            available = ", ".join(presets.keys()) or "(无)"
            raise SystemExit(f"[错误] 未找到 PyBullet 场景预设 '{preset_name}'；可选：{available}")
        # 将通用 PyBullet 参数与具体预设合并，预设中的同名字段优先。
        merged = {k: v for k, v in pb_cfg.items() if k not in {"preset", "presets"}}
        merged.update(presets[preset_name] or {})
        if args.gui is not None:
            merged["gui"] = args.gui

        drones = normalize_drones(merged.get("drones"), ["uav_1", "uav_2"])
        drone_payloads = merged.get("drone_payloads", {})
        if not isinstance(drone_payloads, dict):
            raise SystemExit("[错误] simulator.pybullet.drone_payloads 须为无人机 ID 到载荷列表的映射")
        for drone_id, payloads in drone_payloads.items():
            if drone_id not in drones:
                raise SystemExit(f"[错误] drone_payloads 包含未知无人机 ID：{drone_id}")
            if not isinstance(payloads, list) or any(not isinstance(payload, str) for payload in payloads):
                raise SystemExit(f"[错误] drone_payloads.{drone_id} 须为字符串列表")
        cmd = [
            python_bin, "-m", "pybullet_sim",
            "--host", host,
            "--port", str(port),
            "--drones", ",".join(drones),
            "--drone-payloads", json.dumps(drone_payloads, ensure_ascii=False),
            "--drone-model", str(merged.get("drone_model", "cf2x")),
            "--camera-pitch-deg", str(merged.get("camera_pitch_deg", 45.0)),
            "--camera-width", str(merged.get("camera_width", 160)),
            "--camera-height", str(merged.get("camera_height", 120)),
            "--preview-hz", str(merged.get("preview_hz", 10.0)),
        ]
        if merged.get("gui", True):
            cmd.append("--gui")
            if merged.get("gui_shadows", False):
                cmd.append("--gui-shadows")
        if merged.get("camera_hz") is not None:
            cmd += ["--camera-hz", str(merged["camera_hz"])]
        if merged.get("camera_coverage") is False:
            cmd.append("--no-camera-coverage")
        for name in ("friendly_count", "intruder_count", "person_seed", "friendly_speed", "intruder_speed"):
            if merged.get(name) is not None:
                cmd += ["--" + name.replace("_", "-"), str(merged[name])]
        if "initial_positions" in merged:
            initial_positions = merged["initial_positions"]
            if not isinstance(initial_positions, dict):
                raise SystemExit("[错误] simulator.pybullet.initial_positions 须为无人机 ID 到 [x, y, z] 的映射")
            cmd += ["--initial-positions", json.dumps(initial_positions, ensure_ascii=False)]
        scene_raw = merged.get("scene")
        if scene_raw:
            scene_path = Path(str(scene_raw))
            if not scene_path.is_absolute():
                scene_path = REPO_ROOT / scene_path
            if not scene_path.exists():
                raise SystemExit(f"[错误] PyBullet 场景文件不存在：{scene_path}")
            cmd += ["--scene", str(scene_path)]
        mode_tag = "GUI" if merged.get("gui", True) else "无头"
        effective_payloads = {drone_id: drone_payloads.get(drone_id, ["rgbd_camera"]) for drone_id in drones}
        cargo_drones = ", ".join(key for key, payloads in effective_payloads.items() if "cargo_dropper" in payloads)
        summary = (
            f"pybullet:{preset_name}（{mode_tag}，载荷={json.dumps(effective_payloads, ensure_ascii=False)}，"
            f"投送机={cargo_drones or '无'}）"
        )
        return ServiceSpec("simulator", host, port, cmd, REPO_ROOT, startup_timeout_sec=timeout, summary=summary), drones

    raise SystemExit(f"[错误] 不支持的仿真器类型 '{sim_type}'，仅支持 pybullet | simple")


def build_backend_spec(
    cfg: dict[str, Any], python_bin: str, sim_spec: ServiceSpec, sim_drones: list[str], frontend_port: int,
) -> ServiceSpec:
    be_cfg = cfg.get("backend") or {}
    host = str(be_cfg.get("host", "127.0.0.1"))
    port = int(be_cfg.get("port", 8000))
    timeout = float(be_cfg.get("startup_timeout_sec", 15))

    cmd = [python_bin, "-m", "uvicorn", "ump.main:app", "--host", host, "--port", str(port)]
    if be_cfg.get("reload", False):
        cmd.append("--reload")

    env: dict[str, str] = {
        "UMP_CLOCK_MODE": str(be_cfg.get("clock_mode", "sim")),
        "UMP_AUTO_CONNECT_SIM": "1" if be_cfg.get("auto_connect_sim", True) else "0",
        "UMP_SIM_BASE_URL": f"http://{sim_spec.host}:{sim_spec.port}",
        "UMP_CORS_ORIGINS": f"http://localhost:{frontend_port},http://127.0.0.1:{frontend_port}",
    }
    if config_file := be_cfg.get("config_file"):
        path = Path(str(config_file)).expanduser()
        env["UMP_CONFIG_PATH"] = os.getenv("UMP_CONFIG_PATH", str((REPO_ROOT / path).resolve()))
    if be_cfg.get("sync_sim_drones", True):
        env["UMP_DEFAULT_DRONES"] = ",".join(sim_drones)
    if be_cfg.get("db_path"):
        env["UMP_DB_PATH"] = str(be_cfg["db_path"])
    if be_cfg.get("maps_dir"):
        maps_dir = Path(str(be_cfg["maps_dir"]))
        env["UMP_MAPS_DIR"] = str(maps_dir if maps_dir.is_absolute() else REPO_ROOT / maps_dir)
    for key, value in (be_cfg.get("env") or {}).items():
        env[str(key)] = str(value)

    summary = f"http://{host}:{port} (clock={env['UMP_CLOCK_MODE']})"
    return ServiceSpec("backend", host, port, cmd, REPO_ROOT, env=env, startup_timeout_sec=timeout, summary=summary)


def build_frontend_spec(cfg: dict[str, Any]) -> ServiceSpec:
    fe_cfg = cfg.get("frontend") or {}
    host = str(fe_cfg.get("host", "127.0.0.1"))
    port = int(fe_cfg.get("port", 5173))
    timeout = float(fe_cfg.get("startup_timeout_sec", 15))
    # 使用 --strictPort 避免端口异常时 Vite 静默漂移到其他端口。
    cmd = ["npm", "run", "dev", "--", "--host", host, "--port", str(port), "--strictPort"]
    return ServiceSpec(
        "frontend", host, port, cmd, REPO_ROOT / "frontend",
        startup_timeout_sec=timeout, summary=f"http://{host}:{port}",
    )


def find_listening_pids(port: int) -> list[int]:
    # 仅匹配 LISTEN 状态，避免误杀浏览器等客户端连接。
    result = subprocess.run(
        ["lsof", "-nP", f"-iTCP:{port}", "-sTCP:LISTEN", "-t"],
        capture_output=True, text=True, check=False,
    )
    if result.returncode not in (0, 1):
        raise RuntimeError(f"lsof 检查端口 {port} 失败：{result.stderr.strip()}")
    self_pid = os.getpid()
    pids: list[int] = []
    for line in result.stdout.splitlines():
        line = line.strip()
        if line.isdigit():
            pid = int(line)
            if pid != self_pid and pid not in pids:
                pids.append(pid)
    return pids


def free_port(port: int, name: str, *, dry_run: bool) -> None:
    pids = find_listening_pids(port)
    if not pids:
        print(f"[端口] {name} (:{port}) 未被占用")
        return
    if dry_run:
        print(f"[预览] 将关闭占用 {name} (:{port}) 的进程：{pids}")
        return

    print(f"[清理] 关闭占用 {name} (:{port}) 的进程：{pids}")
    for pid in pids:
        try:
            os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            pass

    deadline = time.monotonic() + 3.0
    while time.monotonic() < deadline:
        remaining = find_listening_pids(port)
        if not remaining:
            return
        time.sleep(0.15)

    remaining = find_listening_pids(port)
    if remaining:
        print(f"[清理] 端口 :{port} 仍被占用，发送 SIGKILL：{remaining}")
        for pid in remaining:
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        time.sleep(0.3)
    if find_listening_pids(port):
        raise RuntimeError(f"无法释放端口 :{port}（{name}）")


def wait_for_port(
    host: str, port: int, timeout_sec: float, proc: subprocess.Popen[Any], *, stopping: Callable[[], bool] | None = None,
) -> bool:
    probe_host = "127.0.0.1" if host in {"0.0.0.0", "::", ""} else host
    deadline = time.monotonic() + timeout_sec
    while time.monotonic() < deadline:
        if proc.poll() is not None or (stopping is not None and stopping()):
            return False
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.settimeout(0.3)
            if sock.connect_ex((probe_host, port)) == 0:
                return True
        time.sleep(0.2)
    return False


def build_env(extra: dict[str, str]) -> dict[str, str]:
    env = os.environ.copy()
    env["PYTHONUNBUFFERED"] = "1"
    env.update(extra)
    return env


def signal_group(proc: subprocess.Popen[Any], sig: signal.Signals) -> None:
    try:
        os.killpg(proc.pid, sig)
    except ProcessLookupError:
        return


def stop_processes(running: list[tuple[ServiceSpec, subprocess.Popen[Any]]]) -> None:
    for _, proc in reversed(running):
        signal_group(proc, signal.SIGTERM)
    deadline = time.monotonic() + 4.0
    for _, proc in reversed(running):
        remaining = max(0.0, deadline - time.monotonic())
        try:
            proc.wait(timeout=remaining)
        except subprocess.TimeoutExpired:
            signal_group(proc, signal.SIGKILL)
            proc.wait()


def create_log_session(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    with (root / ".lock").open("a") as lock:
        # 并发启动时串行分配目录并更新 latest；同一秒启动则等下一秒。
        fcntl.flock(lock, fcntl.LOCK_EX)
        while True:
            now = datetime.now()
            session = root / f"{now:%Y%m%d_%H%M%S}"
            try:
                session.mkdir()
                break
            except FileExistsError:
                time.sleep(1 - now.microsecond / 1_000_000)
        pending_link = root / ".latest.tmp"
        pending_link.unlink(missing_ok=True)
        pending_link.symlink_to(session.name, target_is_directory=True)
        pending_link.replace(root / "latest")
        sessions = sorted(
            path for path in root.iterdir()
            if path != session and re.fullmatch(r"\d{8}_\d{6}", path.name) and not path.is_symlink() and path.is_dir()
        )
        sessions.append(session)
        for old_session in sessions[:-SESSION_RETENTION]:
            shutil.rmtree(old_session)
    return session


def stream_output(
    label: str, pipe: BinaryIO, service_log: BinaryIO, combined: BinaryIO, lock: threading.Lock,
) -> None:
    prefix = f"[{label}] ".encode()
    with pipe:
        for line in pipe:
            service_log.write(line)
            service_log.flush()
            with lock:
                entry = prefix + line
                if not entry.endswith(b"\n"):
                    entry += b"\n"
                combined.write(entry)
                combined.flush()
                sys.stdout.write(entry.decode("utf-8", errors="replace"))
                sys.stdout.flush()


def run_foreground(specs: list[ServiceSpec], session: Path) -> int:
    running: list[tuple[ServiceSpec, subprocess.Popen[bytes]]] = []
    readers: list[tuple[subprocess.Popen[bytes], threading.Thread]] = []
    output_lock = threading.Lock()
    stopping = False

    def handle_signal(_signum: int, _frame: Any) -> None:
        nonlocal stopping
        stopping = True

    with ExitStack() as logs:
        combined = logs.enter_context((session / "combined.log").open("wb"))
        for sig in (signal.SIGINT, signal.SIGTERM):
            previous = signal.signal(sig, handle_signal)
            logs.callback(signal.signal, sig, previous)
        try:
            for spec in specs:
                if stopping:
                    return 0
                print(f"[启动] {spec.name}: {spec.summary}")
                service_log = logs.enter_context((session / f"{spec.name}.log").open("wb"))
                # 每个子进程独立进程组，确保停止时连同 npm 派生的 Vite 子进程一并退出。
                proc = subprocess.Popen(
                    spec.cmd,
                    cwd=spec.cwd,
                    env=build_env(spec.env),
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    start_new_session=True,
                )
                running.append((spec, proc))
                assert proc.stdout is not None
                reader = threading.Thread(
                    target=stream_output, args=(spec.name, proc.stdout, service_log, combined, output_lock),
                )
                reader.start()
                readers.append((proc, reader))
                ready = wait_for_port(spec.host, spec.port, spec.startup_timeout_sec, proc, stopping=lambda: stopping)
                if stopping:
                    return 0
                if not ready:
                    code = proc.poll()
                    reason = f"进程提前退出（exit={code}）" if code is not None else f"超过 {spec.startup_timeout_sec:g}s 未监听 :{spec.port}"
                    print(f"[错误] {spec.name} 启动失败：{reason}")
                    return 1
                print(f"[就绪] {spec.name} 已监听 :{spec.port}")

            print("[运行中] 所有已选服务均已就绪，按 Ctrl+C 停止本次启动的服务。")
            print(f"[日志] {session}（latest: {session.parent / 'latest'}）")
            while not stopping:
                for spec, proc in running:
                    code = proc.poll()
                    if code is not None:
                        print(f"[退出] {spec.name} 已退出（code={code}），正在收尾其余服务...")
                        return code
                time.sleep(0.3)
            return 0
        finally:
            stop_processes(running)
            for proc, reader in readers:
                reader.join(timeout=1)
                if reader.is_alive():
                    # npm 等父进程可能先退出，此时由同组的子进程持有日志管道。
                    signal_group(proc, signal.SIGKILL)
                    reader.join()


def run_background(specs: list[ServiceSpec], session: Path) -> int:
    started: list[tuple[ServiceSpec, subprocess.Popen[Any], Path]] = []

    for spec in specs:
        log_path = session / f"{spec.name}.log"
        print(f"[启动] {spec.name}: {spec.summary}")
        with log_path.open("wb") as log_file:
            proc = subprocess.Popen(
                spec.cmd,
                cwd=spec.cwd,
                env=build_env(spec.env),
                stdin=subprocess.DEVNULL,
                stdout=log_file,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
        if not wait_for_port(spec.host, spec.port, spec.startup_timeout_sec, proc):
            code = proc.poll()
            reason = f"进程提前退出（exit={code}）" if code is not None else f"超过 {spec.startup_timeout_sec:g}s 未监听 :{spec.port}"
            print(f"[错误] {spec.name} 启动失败：{reason}；请查看日志：{log_path}")
            return 1
        started.append((spec, proc, log_path))

    print("\n=== 后台服务已就绪 ===")
    for spec, proc, log_path in started:
        print(f"  - {spec.name:<9} PID={proc.pid:<7} :{spec.port:<5} {spec.summary} | 日志: {log_path}")
    return 0


def main() -> int:
    args = parse_args()
    cfg = load_config(args.config)
    actions = resolve_actions(cfg, args)
    python_bin = resolve_python(cfg)

    run_mode = "foreground" if args.fg else ("background" if args.bg else str(cfg.get("run_mode", "foreground")).strip().lower())
    if run_mode not in {"foreground", "background"}:
        raise SystemExit(f"[错误] run_mode 仅支持 foreground | background，当前为 '{run_mode}'")
    kill_occupied = bool(cfg.get("kill_occupied_ports", True))

    frontend_spec = build_frontend_spec(cfg)
    sim_spec, sim_drones = build_simulator_spec(cfg, python_bin, args)
    backend_spec = build_backend_spec(cfg, python_bin, sim_spec, sim_drones, frontend_spec.port)
    specs_by_name = {"simulator": sim_spec, "backend": backend_spec, "frontend": frontend_spec}

    print(f"[配置] {args.config} | 模式={run_mode} | 计划=" + ", ".join(f"{k}:{actions[k]}" for k in SERVICE_ORDER))

    # 第一步：先清理所有 stop 以及（若开启清理）start 目标的占用端口。
    for name in SERVICE_ORDER:
        action = actions[name]
        spec = specs_by_name[name]
        if action == "stop" or (action == "start" and kill_occupied):
            free_port(spec.port, name, dry_run=args.dry_run)

    to_start = [specs_by_name[name] for name in SERVICE_ORDER if actions[name] == "start"]
    if not to_start:
        print("[完成] 本次无需要启动的服务。")
        return 0

    if args.dry_run:
        combined_hint = "、combined.log" if run_mode == "foreground" else ""
        print(f"[预览] 日志目录：{LOG_DIR}/<YYYYMMDD_HHMMSS>/（latest 指向最新会话，保留 {SESSION_RETENTION} 次）")
        print(f"[预览] 日志文件：{'、'.join(f'{spec.name}.log' for spec in to_start)}{combined_hint}")
        for spec in to_start:
            env_hint = " ".join(f"{k}={shlex.quote(v)}" for k, v in spec.env.items())
            cmd_str = shlex.join(spec.cmd)
            print(f"[预览] 启动 {spec.name} ({spec.summary}):")
            if env_hint:
                print(f"       ENV: {env_hint}")
            print(f"       CWD: {spec.cwd}")
            print(f"       CMD: {cmd_str}")
        return 0

    session = create_log_session(LOG_DIR)
    try:
        return run_background(to_start, session) if run_mode == "background" else run_foreground(to_start, session)
    finally:
        print(f"[日志] {session}（latest: {LOG_DIR / 'latest'}）")


if __name__ == "__main__":
    raise SystemExit(main())
