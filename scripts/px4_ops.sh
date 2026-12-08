#!/usr/bin/env bash
# UMP Mac 端 PX4 联调与运维一键工具箱
# 修改下方默认值（或运行时通过环境变量 UBUNTU_IP / PX4_PORT 覆盖）即可适配不同实验环境。

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"

PYTHON_BIN="${UMP_PYTHON_BIN:-/opt/homebrew/Caskroom/miniforge/base/envs/ump/bin/python}"
PYTEST_BIN="$(dirname "${PYTHON_BIN}")/pytest"
UBUNTU_IP="${UBUNTU_IP:-10.96.138.94}"
PX4_PORT="${PX4_PORT:-14540}"
PX4_LAUNCH_CFG="${REPO_ROOT}/launch.px4.yaml"

print_help() {
  cat <<EOF
UMP Mac 端 PX4 一键运维脚本（默认目标: ${UBUNTU_IP}:${PX4_PORT}）

用法：./scripts/px4_ops.sh <命令> [参数...]

常用启停命令：
  up [--bg|--dry-run]           一键启动 PX4 实时后端 + 前端控制台（Ctrl+C 全部停止）
  bg                            后台模式启动 PX4 实时后端 + 前端控制台
  stop                          一键关闭全部本地服务端口（8000 / 5173 / 9200）
  sim [preset] [extra...]       一键切回本地 PyBullet 仿真全栈（默认 preset=cargo_delivery）

PX4 链路与测试命令：
  probe [ip] [port]             探测远程 PX4 原生 MAVLink 心跳、位姿与 GPS 原点（3 秒）
  smoke [ip] [port]             运行跨网真实 PX4 自动起飞-航点-降落冒烟测试
  test                          运行 Mac 端 PX4 插件离线合规与核心回归测试
  diagnose [run_id]             一键诊断最近一次（或指定）任务运行日志

环境变量覆盖示例：
  UBUNTU_IP=100.x.x.x ./scripts/px4_ops.sh probe
  ./scripts/px4_ops.sh probe 10.96.138.94 14541
  ./scripts/px4_ops.sh smoke 10.96.138.94 14540
EOF
}

cmd_up() {
  echo ">>> 启动 UMP PX4 实时控制台（clock=realtime）"
  echo ">>> 浏览器地址: http://127.0.0.1:5173"
  echo ">>> PX4 推荐连接地址:"
  echo "    - 单机 / 1号机: udpout:${UBUNTU_IP}:${PX4_PORT}"
  echo "    - 双机 2号机  : udpout:${UBUNTU_IP}:$((PX4_PORT + 1))"
  echo "    - 外场数传示例: serial:/dev/tty.usbserial-xxx:57600"
  cd "${REPO_ROOT}"
  exec "${PYTHON_BIN}" "${REPO_ROOT}/scripts/launch.py" -c "${PX4_LAUNCH_CFG}" "$@"
}

cmd_probe() {
  local ip="${1:-${UBUNTU_IP}}"
  local port="${2:-${PX4_PORT}}"
  echo ">>> 探测原生 MAVLink v2 链路: udpout:${ip}:${port} (等待约 3 秒)..."
  "${PYTHON_BIN}" - "${ip}" "${port}" <<'PY'
import socket
import sys
import time
from pymavlink.dialects.v20 import common as mav

ip, port = sys.argv[1], int(sys.argv[2])
target = (ip, port)
sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
sock.bind(("0.0.0.0", 0))
sock.settimeout(0.4)

class Sink:
    def write(self, data: bytes) -> None:
        sock.sendto(data, target)

link = mav.MAVLink(Sink(), srcSystem=255, srcComponent=mav.MAV_COMP_ID_MISSIONPLANNER)
link.robust_parsing = True

counts: dict[str, int] = {}
senders: set[tuple[str, int]] = set()
heartbeats: list[tuple[int, int, bool]] = []
home_lla: tuple[float, float, float] | None = None

deadline = time.monotonic() + 3.0
next_hb = 0.0
requested_home = False

while time.monotonic() < deadline:
    now = time.monotonic()
    if now >= next_hb:
        link.heartbeat_send(mav.MAV_TYPE_GCS, mav.MAV_AUTOPILOT_INVALID, 0, 0, mav.MAV_STATE_ACTIVE)
        next_hb = now + 0.5
    try:
        data, addr = sock.recvfrom(65535)
    except socket.timeout:
        continue
    senders.add(addr)
    for msg in link.parse_buffer(data) or ():
        kind = msg.get_type()
        counts[kind] = counts.get(kind, 0) + 1
        if kind == "HEARTBEAT" and msg.autopilot == mav.MAV_AUTOPILOT_PX4:
            sysid, compid = msg.get_srcSystem(), msg.get_srcComponent()
            armed = bool(msg.base_mode & mav.MAV_MODE_FLAG_SAFETY_ARMED)
            if not any(item[0] == sysid for item in heartbeats):
                heartbeats.append((sysid, compid, armed))
            if not requested_home:
                link.command_long_send(
                    sysid, compid, mav.MAV_CMD_REQUEST_MESSAGE, 0,
                    mav.MAVLINK_MSG_ID_HOME_POSITION, 0, 0, 0, 0, 0, 0,
                )
                requested_home = True
        elif kind == "HOME_POSITION":
            home_lla = (msg.latitude / 1e7, msg.longitude / 1e7, msg.altitude / 1000.0)

sock.close()
if not senders:
    print(f"[失败] 未收到 {ip}:{port} 的任何 MAVLink 报文。请检查 Ubuntu 仿真是否已启动、IP 是否正确及防火墙端口。")
    sys.exit(1)

print(f"[成功] 已收到来自 {sorted(senders)} 的原生 MAVLink v2 遥测")
print(f"  PX4 飞控心跳 (sysid, compid, armed): {heartbeats or '无 PX4 心跳'}")
if home_lla:
    print(f"  HOME 原点 (lat, lon, alt_amsl)     : {home_lla[0]:.6f}, {home_lla[1]:.6f}, {home_lla[2]:.2f} m")
key_msgs = ("HEARTBEAT", "LOCAL_POSITION_NED", "ATTITUDE", "GLOBAL_POSITION_INT", "HOME_POSITION", "EXTENDED_SYS_STATE", "SYS_STATUS")
summary = ", ".join(f"{k}={counts.get(k, 0)}" for k in key_msgs)
print(f"  关键消息计数                        : {summary}")
PY
}

cmd_smoke() {
  local ip="${1:-${UBUNTU_IP}}"
  local port="${2:-${PX4_PORT}}"
  if lsof -nP -iTCP:8000 -sTCP:LISTEN >/dev/null 2>&1; then
    echo "[提示] 检测到本机 8000 端口后端正在运行。若网页已连接同一 PX4 端口，建议先执行 ./scripts/px4_ops.sh stop 避免端口抢占。"
  fi
  echo ">>> 运行真实 PX4 SITL 自动起飞-航点-降落冒烟测试: udpout:${ip}:${port}"
  cd "${REPO_ROOT}"
  exec env PX4_MAVLINK_URL="udpout:${ip}:${port}" \
    "${PYTEST_BIN}" backend/tests/test_m24_px4_mavlink_adapter.py -v -k external_px4_sitl
}

cmd_test() {
  echo ">>> 运行 Mac 端 PX4 适配器离线合规与核心回归测试..."
  cd "${REPO_ROOT}"
  exec "${PYTEST_BIN}" \
    backend/tests/test_m24_px4_mavlink_adapter.py \
    backend/tests/test_contracts.py \
    backend/tests/test_drone_adapter_compliance.py -q
}

cmd_sim() {
  local preset="${1:-cargo_delivery}"
  if [[ $# -gt 0 ]]; then
    shift
  fi
  echo ">>> 启动本地 PyBullet 仿真全栈（preset=${preset}）"
  cd "${REPO_ROOT}"
  exec "${PYTHON_BIN}" "${REPO_ROOT}/scripts/launch.py" \
    --only simulator,backend,frontend --preset "${preset}" "$@"
}

cmd_diagnose() {
  cd "${REPO_ROOT}"
  exec "${PYTHON_BIN}" "${REPO_ROOT}/scripts/diagnose_run.py" "$@"
}

ACTION="${1:-help}"
if [[ $# -gt 0 ]]; then
  shift
fi

case "${ACTION}" in
  up|start)
    cmd_up "$@"
    ;;
  bg)
    cmd_up --bg "$@"
    ;;
  stop)
    cd "${REPO_ROOT}"
    exec "${PYTHON_BIN}" "${REPO_ROOT}/scripts/launch.py" -c "${PX4_LAUNCH_CFG}" --stop all
    ;;
  probe)
    cmd_probe "$@"
    ;;
  smoke)
    cmd_smoke "$@"
    ;;
  test)
    cmd_test
    ;;
  sim)
    cmd_sim "$@"
    ;;
  diagnose)
    cmd_diagnose "$@"
    ;;
  help|-h|--help)
    print_help
    ;;
  *)
    echo "[错误] 未知命令: ${ACTION}" >&2
    echo "" >&2
    print_help >&2
    exit 1
    ;;
esac
