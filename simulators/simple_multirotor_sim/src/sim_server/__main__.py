import argparse
import json
import logging
import math
import os

import uvicorn

from .flight import parse_positions
from .service import create_app

logger = logging.getLogger(__package__)


def main() -> None:
    parser = argparse.ArgumentParser(description="UMP Drone Wire Protocol v1.2 仿真服务")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=9200)
    parser.add_argument("--time-scale", type=float, default=1.0)
    parser.add_argument("--drones", default="uav_1,uav_2", help="逗号分隔的无人机 ID")
    parser.add_argument("--initial-positions", default="{}", help='JSON 对象，如 {"uav_2":[2,0,0]}')
    parser.add_argument("--geofence-bounds", type=float, nargs=4, metavar=("MIN_X", "MIN_Y", "MAX_X", "MAX_Y"))
    parser.add_argument("--max-altitude", type=float)
    args = parser.parse_args()
    ids = [value.strip() for value in args.drones.split(",")]
    if not all(ids) or len(set(ids)) != len(ids):
        parser.error("--drones 需要非空且不重复的 ID")
    if not math.isfinite(args.time_scale) or args.time_scale <= 0:
        parser.error("--time-scale 必须为正有限数")
    bounds = None
    if args.geofence_bounds is not None:
        left, bottom, right, top = args.geofence_bounds
        bounds = (left, bottom, right, top)
        if not all(map(math.isfinite, bounds)) or left >= right or bottom >= top:
            parser.error("--geofence-bounds 须为有限坐标，且最小值小于最大值")
    if args.max_altitude is not None and (not math.isfinite(args.max_altitude) or args.max_altitude <= 0):
        parser.error("--max-altitude 必须为正有限数")
    level = logging.getLevelNamesMapping().get(os.getenv("UMP_SIM_LOG_LEVEL", "INFO").strip().upper(), logging.INFO)
    logging.basicConfig(
        level=level, format="%(asctime)s.%(msecs)03d | %(levelname)-7s | %(name)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    try:
        overrides = json.loads(args.initial_positions)
        if not isinstance(overrides, dict):
            raise ValueError("--initial-positions 必须是 JSON 对象")
        positions = parse_positions(ids, overrides)
    except ValueError as exc:
        logger.warning("启动参数无效 status=REJECTED error=%s", exc)
        parser.error(str(exc))
    logger.info("启动运动学仿真器 host=%s port=%s time_scale=%s drone_ids=%s", args.host, args.port, args.time_scale, ids)
    app = create_app(positions, args.time_scale, geofence_bounds=bounds, max_altitude=args.max_altitude)
    uvicorn.run(app, host=args.host, port=args.port, access_log=False)


if __name__ == "__main__":
    main()
