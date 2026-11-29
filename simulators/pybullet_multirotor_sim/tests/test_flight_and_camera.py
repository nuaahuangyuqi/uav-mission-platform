from math import dist
from typing import Any

import numpy as np
import pytest
from gym_pybullet_drones.envs.CtrlAviary import CtrlAviary
from gym_pybullet_drones.utils.enums import DroneModel
from numpy.typing import NDArray

from pybullet_sim import camera
from pybullet_sim.flight import CONTROL_HZ, Fleet
from pybullet_sim.scene import load_scene
from pybullet_sim.service import Simulation
from pybullet_sim.wire import DroneConfiguration, FleetDroneConfiguration


@pytest.mark.parametrize("model", [DroneModel.CF2X, DroneModel.CF2P])
def test_four_motor_flight_and_fleet_reconfiguration(model: DroneModel) -> None:
    fleet = Fleet(load_scene(None), ["uav_1"], model=model)
    drone = fleet.drones["uav_1"]

    def complete(cmd: str, skill: str, seconds: int, **params: float) -> dict[str, Any]:
        fleet.execute(drone.drone_id, cmd, skill, params)
        for _ in range(seconds * CONTROL_HZ):
            fleet.step()
            assert np.linalg.norm(drone.observation[7:9]) < 0.65
            record = fleet.query(drone.drone_id, cmd)
            if record["status"] != "RUNNING":
                assert record["status"] == "SUCCEEDED", record
                return record
        pytest.fail(f"{skill} 未进入终态：{drone.state()}")

    try:
        env = fleet.env
        assert isinstance(env, CtrlAviary)
        assert (env.PYB_FREQ, env.CTRL_FREQ, env.PYB_STEPS_PER_CTRL) == (240, 48, 5)
        fleet.step()
        assert not drone.observation[16:20].any()
        complete("up", "TAKEOFF", 5, altitude=3)
        complete("long", "GOTO", 10, x=18, y=0, z=3, speed=50)
        assert dist(drone.position, (18, 0, 3)) < 0.15
        assert np.all(drone.observation[16:20] > 0)
        assert np.ptp(drone.observation[16:20]) > 0

        fleet.execute("uav_1", "back", "GOTO", {"x": 0, "y": 0, "z": 3, "speed": 3})
        for _ in range(CONTROL_HZ):
            fleet.step()
        position = drone.position
        velocity = drone.observation[10:13].copy()
        assert np.linalg.norm(velocity) > 0.5
        assert fleet.cancel("uav_1", "back") == {"cancelled": True, "drone_status": "HOVERING"}
        assert fleet.query("uav_1", "back")["status"] == "PREEMPTED"
        assert drone.hold == position
        np.testing.assert_array_equal(drone.observation[10:13], velocity)
        for _ in range(3 * CONTROL_HZ):
            fleet.step()
        assert dist(drone.position, position) < 0.15
        assert np.linalg.norm(drone.observation[10:13]) < 0.2
        complete("return", "RTL", 12)
        assert drone.position[2] == 0
        assert dist(drone.position, drone.home) < 0.15
        assert not drone.observation[16:20].any()
        complete("park-away", "GOTO", 8, x=2, y=0, z=0)
        assert drone.position[2] == 0
        complete("return-from-ground", "RTL", 8)
        assert dist(drone.position, drone.home) < 0.15

        configured = fleet.configure_drone("uav_1", DroneConfiguration.model_validate({
            "initial_pose": {"x": 0, "y": -2}, "payloads": [], "battery_pct": 77,
        }))
        assert fleet.env is env and configured["battery_pct"] == 77
        assert configured["payloads"] == [] and drone.position == (0, -2, 0)
        fleet.configure_fleet([FleetDroneConfiguration(drone_id="uav_2")])
        assert fleet.env is not env
        assert fleet.query("uav_1", "return")["status"] == "SUCCEEDED"
        assert drone.position == (0, -2, 0)
    finally:
        fleet.close()


def test_camera_captures_at_most_one_frame_per_tick_and_encodes_on_demand(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fleet = Fleet(load_scene(None), ["uav_1", "uav_2"])
    rgbd = camera.Camera(45)
    simulation = Simulation(fleet, rgbd, camera_hz=3.0)
    sizes = []
    encode = camera._jpeg

    def count_encoding(pixels: NDArray[np.uint8]) -> bytes:
        sizes.append(pixels.shape)
        return encode(pixels)

    monkeypatch.setattr(camera, "_jpeg", count_encoding)
    try:
        for expected in ("uav_1", "uav_2"):
            simulation.step()
            assert simulation.image(expected).timestamp == fleet.sim_time
        first, second = (simulation.image(key) for key in fleet.drones)
        assert first.timestamp != second.timestamp
        assert not sizes
        assert first.rgb_jpeg.startswith(b"\xff\xd8")
        assert first.depth_jpeg.startswith(b"\xff\xd8")
        assert first.rgb_jpeg is first.rgb_jpeg
        assert sizes == [(120, 160, 3), (120, 160)]
    finally:
        fleet.close()
