import argparse
import json
import logging
import os
import signal
from math import isfinite
from pathlib import Path
from threading import Event, Thread
from time import perf_counter
from types import FrameType

import pybullet as p
import uvicorn
from gym_pybullet_drones.utils.enums import DroneModel

from .camera import HEIGHT, WIDTH, Camera
from .flight import DT, Fleet, parse_drone_payloads
from .gui import GuiControls
from .scene import PersonConfig, Scene, load_scene
from .service import DEFAULT_PREVIEW_HZ, Simulation, create_app

logger = logging.getLogger(__package__)


def run(
    scene: Scene, ids: list[str], *, host: str, port: int, gui: bool, gui_shadows: bool,
    drone_model: DroneModel, pitch: float, camera_width: int, camera_height: int, camera_hz: float, preview_hz: float,
    drone_payloads: dict[str, list[str]] | None = None,
    initial_positions: dict[str, list[float]] | None = None,
    camera_coverage: bool = True,
) -> None:
    stopped = Event()

    def stop(signum: int, frame: FrameType | None) -> None:
        stopped.set()

    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, stop)

    # Cocoa 窗口、物理与相机都由主线程拥有，HTTP 守护线程通过请求队列交接。
    fleet = Fleet(
        scene, ids, model=drone_model, gui=gui, gui_shadows=gui_shadows,
        drone_payloads=drone_payloads, initial_positions=initial_positions,
    )
    try:
        camera = Camera(
            pitch, width=camera_width, height=camera_height, gui=gui, obstacles=scene.obstacles,
            coverage=camera_coverage,
        )
        simulation = Simulation(fleet, camera, camera_hz=camera_hz, preview_hz=preview_hz)
        controls = GuiControls() if gui else None
        app = create_app(simulation, scene.export_map())
        server = uvicorn.Server(uvicorn.Config(app, host=host, port=port, timeout_graceful_shutdown=2, access_log=False))
        thread = Thread(target=server.run, daemon=True, name="pybullet-http")
        thread.start()
        try:
            while thread.is_alive() and not stopped.is_set():
                client = fleet.client
                if client is not None and not p.isConnected(client):
                    break
                started = perf_counter()
                simulation.step()
                if controls is not None:
                    controls.step(fleet)
                # 每次从本次开始时间配速，慢帧之后不追赶；协议时钟只数控制 tick。
                stopped.wait(max(0.0, DT - (perf_counter() - started)))
        except Exception:
            logger.error("物理主循环异常 sim_time=%.3f", fleet.sim_time, exc_info=True)
            raise
        finally:
            server.should_exit = True
            thread.join(timeout=3)
        if not server.started:
            raise RuntimeError("PyBullet HTTP 服务未能启动")
    finally:
        fleet.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="独立 PyBullet 多旋翼 RGB-D 仿真器")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=9200)
    parser.add_argument("--gui", action="store_true")
    parser.add_argument("--gui-shadows", action="store_true", help="在 GUI 中启用实时阴影")
    parser.add_argument("--drones", default="uav_1,uav_2")
    parser.add_argument("--initial-positions", help='无人机 ID 到 ENU 初位的 JSON 对象，如 {"uav_2":[2,0,0]}')
    parser.add_argument("--drone-payloads", default="{}", help="无人机 ID 到载荷列表的 JSON 对象")
    parser.add_argument("--drone-model", choices=("cf2x", "cf2p"), default="cf2x")
    parser.add_argument("--scene", type=Path)
    parser.add_argument("--friendly-count", type=int, help="蓝球数量，默认读取场景")
    parser.add_argument("--intruder-count", type=int, help="红球数量，默认读取场景")
    parser.add_argument("--person-seed", type=int, help="漫游随机种子，默认读取场景")
    parser.add_argument("--friendly-speed", type=float, help="蓝球漫游速度（米/秒），默认读取场景")
    parser.add_argument("--intruder-speed", type=float, help="红球漫游速度（米/秒），默认读取场景")
    parser.add_argument("--camera-pitch-deg", type=float, default=45.0)
    parser.add_argument("--camera-width", type=int, default=WIDTH)
    parser.add_argument("--camera-height", type=int, default=HEIGHT)
    parser.add_argument("--camera-hz", type=float, help="每架相机的后台观测频率，GUI 默认 2 Hz，无头默认 3 Hz")
    parser.add_argument("--no-camera-coverage", action="store_true", help="关闭覆盖格和可见外环计算，保留视觉检测")
    parser.add_argument("--preview-hz", type=float, default=DEFAULT_PREVIEW_HZ, help="按需相机预览的刷新频率，默认 %(default)g Hz")
    parser.add_argument("--export-map", type=Path, help="导出 ENU 地图后退出")
    args = parser.parse_args()
    ids = [drone_id.strip() for drone_id in args.drones.split(",")]
    if not all(ids) or len(ids) != len(set(ids)):
        parser.error("--drones 须为逗号分隔的非空唯一标识")
    if not 0 <= args.camera_pitch_deg <= 90:
        parser.error("--camera-pitch-deg 须在 0 到 90 度之间")
    if args.camera_width < 1 or args.camera_height < 1:
        parser.error("相机宽高须为正整数")
    camera_hz = args.camera_hz if args.camera_hz is not None else (2.0 if args.gui else 3.0)
    if not isfinite(camera_hz) or camera_hz <= 0:
        parser.error("--camera-hz 须为有限正数")
    if not isfinite(args.preview_hz) or args.preview_hz <= 0:
        parser.error("--preview-hz 须为有限正数")
    level = logging.getLevelNamesMapping().get(os.getenv("UMP_SIM_LOG_LEVEL", "INFO").strip().upper(), logging.INFO)
    logging.basicConfig(
        level=level, format="%(asctime)s.%(msecs)03d | %(levelname)-7s | %(name)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    try:
        drone_payloads = parse_drone_payloads(ids, json.loads(args.drone_payloads))
        initial_positions = json.loads(args.initial_positions) if args.initial_positions is not None else {}
        if not isinstance(initial_positions, dict):
            raise ValueError("--initial-positions 须为 JSON 对象")
        scene = load_scene(args.scene)
        person_fields = ("friendly_count", "intruder_count", "person_seed", "friendly_speed", "intruder_speed")
        person_overrides = {name: getattr(args, name) for name in person_fields if getattr(args, name) is not None}
        if person_overrides:
            if scene.persons is None:
                raise ValueError("只有定义了人员漫游区的场景可覆盖人员参数")
            scene.persons = PersonConfig.model_validate({**scene.persons.model_dump(), **person_overrides})
        if args.export_map is not None:
            args.export_map.write_text(json.dumps(scene.export_map(), ensure_ascii=False, indent=2) + "\n",
                                       encoding="utf-8")
            return
        logger.info("启动 PyBullet host=%s port=%s gui=%s drone_ids=%s", args.host, args.port, args.gui, ids)
        run(
            scene, ids, host=args.host, port=args.port, gui=args.gui, gui_shadows=args.gui_shadows,
            drone_model=DroneModel(args.drone_model), pitch=args.camera_pitch_deg,
            camera_width=args.camera_width, camera_height=args.camera_height, camera_hz=camera_hz,
            preview_hz=args.preview_hz, drone_payloads=drone_payloads, initial_positions=initial_positions,
            camera_coverage=not args.no_camera_coverage,
        )
    except (ValueError, OSError) as exc:
        logger.error("PyBullet 启动或运行失败", exc_info=True)
        parser.error(str(exc))


if __name__ == "__main__":
    main()
