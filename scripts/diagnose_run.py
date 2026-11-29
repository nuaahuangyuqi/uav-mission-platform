#!/usr/bin/env python3
"""汇总任务记录，并按指令 ID 查找同一启动会话的仿真日志。"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import deque
from collections.abc import Iterator
from pathlib import Path
from typing import Any

EXPERIMENTS = Path(__file__).resolve().parents[1] / "experiments"
RUN_DIRECTORY = re.compile(r"\d{8}_\d{6}_(.+)")
LOG_LEVEL = re.compile(r"^(?:\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\.\d{3} \| )?"
                       r"(DEBUG|INFO|WARNING|ERROR|CRITICAL)(?:\s+\||:)")
ALERT_LEVELS = {"WARNING", "ERROR", "CRITICAL"}


def find_run(selector: str | None) -> Path:
    if selector is not None and (directory := Path(selector).expanduser()).is_dir():
        return directory.resolve()
    directories = [
        path for path in EXPERIMENTS.glob("*")
        if (match := RUN_DIRECTORY.fullmatch(path.name)) and path.is_dir()
        and (selector is None or selector in (path.name, match[1]))
    ]
    if not directories:
        raise FileNotFoundError(f"找不到实验目录：{selector or EXPERIMENTS}")
    return max(directories, key=lambda path: (path.name[:15], path.stat().st_mtime_ns))


def read_object(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(value, dict):
            raise ValueError("预期 JSON 对象")
        return value
    except FileNotFoundError:
        return {}
    except ValueError as exc:
        print(f"读取 {path.name} 失败：{exc}", file=sys.stderr)
        return {}


def read_jsonl(path: Path) -> Iterator[dict[str, Any]]:
    if not path.is_file():
        return
    with path.open(encoding="utf-8") as file:
        for number, line in enumerate(file, 1):
            if not line.strip():
                continue
            try:
                record = json.loads(line)
                if not isinstance(record, dict):
                    raise ValueError("预期 JSON 对象")
            except ValueError as exc:
                print(f"跳过 {path.name} 第 {number} 行：{exc}", file=sys.stderr)
                continue
            yield record


def command_anomalies(path: Path) -> list[dict[str, Any]]:
    failures = []
    pending: dict[str, dict[str, Any]] = {}
    for record in read_jsonl(path):
        phase = record.get("phase")
        cmd_id = record.get("cmd_id")
        if phase == "dispatch" and isinstance(cmd_id, str):
            pending[cmd_id] = record
        elif phase in {"succeeded", "failed", "preempted"} and isinstance(cmd_id, str):
            pending.pop(cmd_id, None)
        if phase in {"failed", "preempted"} or record.get("error"):
            failures.append(record)
    return failures + list(pending.values())


def runtime_alerts(path: Path) -> deque[str]:
    alerts: deque[str] = deque(maxlen=40)
    in_traceback = False
    if path.is_file():
        with path.open(encoding="utf-8", errors="replace") as file:
            for line in file:
                line = line.rstrip("\n")
                header = LOG_LEVEL.match(line)
                if header:
                    in_traceback = False
                if "Traceback (most recent call last):" in line:
                    in_traceback = True
                if in_traceback or (header and header[1] in ALERT_LEVELS):
                    alerts.append(line)
    return alerts


def show_simulator(path: Path, command_ids: set[str]) -> None:
    print("  simulator.log 指令上下文（前后各 3 行）")
    if not path.is_file():
        print("  simulator.log 缺失")
        return
    pattern = re.compile(r"(?<![\w-])(?:" + "|".join(map(re.escape, sorted(command_ids))) + r")(?![\w-])") if command_ids else None
    alerts: deque[str] = deque(maxlen=15)
    before: deque[tuple[int, str]] = deque(maxlen=3)
    last_printed = through = 0
    with path.open(encoding="utf-8", errors="replace") as file:
        for number, line in enumerate(file, 1):
            line = line.rstrip("\n")
            header = LOG_LEVEL.match(line)
            if header and header[1] in ALERT_LEVELS:
                alerts.append(line)
            if pattern and pattern.search(line):
                for earlier, context in before:
                    if earlier > last_printed:
                        print(f"  {earlier:>6} | {context}")
                through = number + 3
            if number <= through:
                print(f"  {number:>6} | {line}")
                last_printed = number
            before.append((number, line))
    if not last_printed:
        print("  无匹配指令")
    print("  simulator.log 最近 WARNING/ERROR")
    for line in alerts:
        print(f"  {line}")
    if not alerts:
        print("  无")


def diagnose(directory: Path, session: Path) -> None:
    metrics = read_object(directory / "metrics.json")
    snapshot = read_object(directory / "config_snapshot.json")
    config = snapshot.get("config", {})
    mission = config.get("mission", {})
    run_id = metrics.get("run_id") or snapshot.get("run_id") or directory.name.split("_", 2)[-1]
    events_path = directory / "events.jsonl"
    commands_path = directory / "commands.jsonl"
    runtime_path = directory / "runtime.log"
    simulator_path = session / "simulator.log"
    events = deque(read_jsonl(events_path), maxlen=15)
    anomalies = command_anomalies(commands_path)
    failure_reason = metrics.get("failure_reason")
    if not metrics:
        failure_reason = next((event.get("payload", {}).get("reason") for event in reversed(events)
                               if event.get("event_type") == "NODE_FAILED"), None)

    print(f"1. 任务结论\n  run_id={run_id}\n  目录={directory}")
    print(f"  final_state={metrics.get('final_state', '未知')}\n  failure_reason={failure_reason or '—'}")
    if metrics:
        for key in ("makespan_sec", "total_distance_m", "min_inter_drone_distance_m", "targets_discovered",
                    "targets_confirmed", "replan_count", "patch_applied_count", "patch_rejected_count"):
            if key in metrics:
                value = metrics[key]
                print(f"  {key}={value:.3f}" if isinstance(value, float) else f"  {key}={value}")
    else:
        print("  metrics.json 缺失或不可读，结论参考现有事件和日志")

    print("\n2. 任务配置摘要")
    print(f"  task_plugin_id={config.get('task_plugin_id') or mission.get('task_plugin_id', '—')}")
    print(f"  planner_plugin_id={config.get('planner_plugin_id') or config.get('planner', '—')}")
    monitors = [entry.get("plugin_id") or entry.get("plugin") for entry in config.get("monitors", [])]
    print(f"  monitors={json.dumps(monitors, ensure_ascii=False)}")
    print(f"  drone_ids={json.dumps(config.get('drone_ids', mission.get('assigned_drone_ids', [])), ensure_ascii=False)}")

    print("\n3. 最近事件与异常指令")
    if not events:
        print("  无事件" if events_path.is_file() else "  events.jsonl 缺失")
    for event in events:
        payload = json.dumps(event.get("payload", {}), ensure_ascii=False)
        print(f"  {event.get('timestamp')} {event.get('severity')} {event.get('event_type')} {event.get('source')} {payload}")
    print("  失败、抢占、取消异常及未收到终态的指令")
    if not anomalies:
        print("  无" if commands_path.is_file() else "  commands.jsonl 缺失")
    for record in anomalies:
        details = " ".join(f"{key}={record.get(key)}" for key in (
            "cmd_id", "drone_id", "node_id", "item_id", "skill_name", "phase", "status", "latency_ms", "error",
        ))
        print(f"  {details}")

    print(f"\n4. 关联异常日志\n  会话={session}\n  runtime.log 最近 40 行 WARNING/ERROR 与 traceback")
    alerts = runtime_alerts(runtime_path)
    for line in alerts:
        print(f"  {line}")
    if not alerts:
        print("  无" if runtime_path.is_file() else "  runtime.log 缺失")
    command_ids = {record["cmd_id"] for record in anomalies if isinstance(record.get("cmd_id"), str)}
    # 旧任务的失败 ID 也可能出现在结论或节点失败事件里。
    reasons = [failure_reason, *(event.get("payload", {}).get("reason") for event in events)]
    for reason in reasons:
        if isinstance(reason, str):
            command_ids.update(re.findall(rf"(?<!\w){re.escape(run_id)}_\d+(?!\w)", reason))
    show_simulator(simulator_path, command_ids)

    print("\n5. 完整文件路径")
    for path in (runtime_path, commands_path, simulator_path, session / "backend.log"):
        print(f"  {path.resolve()}{'' if path.is_file() else '（缺失）'}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", nargs="?", help="实验目录或 run_id，默认选最新实验")
    parser.add_argument("--session", type=Path, default=EXPERIMENTS / "logs" / "latest", help="启动会话目录")
    args = parser.parse_args()
    try:
        directory = find_run(args.run)
        diagnose(directory, args.session.expanduser().resolve())
    except OSError as exc:
        parser.exit(1, f"诊断失败：{exc}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
