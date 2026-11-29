import argparse
import json
import math

import uvicorn

from .flight import parse_positions
from .service import create_app


def main() -> None:
    parser = argparse.ArgumentParser(description="UMP Drone Wire Protocol v1.2 仿真服务")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=9200)
    parser.add_argument("--time-scale", type=float, default=1.0)
    parser.add_argument("--drones", default="uav_1,uav_2", help="逗号分隔的无人机 ID")
    parser.add_argument("--initial-positions", default="{}", help='JSON 对象，如 {"uav_2":[2,0,0]}')
    args = parser.parse_args()
    ids = [value.strip() for value in args.drones.split(",")]
    if not all(ids) or len(set(ids)) != len(ids):
        parser.error("--drones 需要非空且不重复的 ID")
    if not math.isfinite(args.time_scale) or args.time_scale <= 0:
        parser.error("--time-scale 必须为正有限数")
    try:
        overrides = json.loads(args.initial_positions)
        if not isinstance(overrides, dict):
            raise ValueError("--initial-positions 必须是 JSON 对象")
        positions = parse_positions(ids, overrides)
    except ValueError as exc:
        parser.error(str(exc))
    uvicorn.run(create_app(positions, args.time_scale), host=args.host, port=args.port, access_log=False)


if __name__ == "__main__":
    main()
