from math import dist, pi
from typing import Any

import numpy as np
import pybullet as p
import pytest
from fastapi.testclient import TestClient
from gym_pybullet_drones.envs.CtrlAviary import CtrlAviary
from gym_pybullet_drones.utils.enums import DroneModel
from numpy.typing import NDArray
from shapely.errors import GEOSException
from shapely.geometry import Point, Polygon

from pybullet_sim import camera
from pybullet_sim.flight import CONTROL_HZ, PHYSICS_HZ, Fleet
from pybullet_sim.gui import GuiControls
from pybullet_sim.scene import load_scene
from pybullet_sim.service import Simulation, create_app
from pybullet_sim.wire import DroneConfiguration, FleetDroneConfiguration, ManualControl


def test_manual_control_preempts_and_holds_on_timeout() -> None:
    fleet = Fleet(load_scene(None), ["uav_1"])
    drone = fleet.drones["uav_1"]
    try:
        start = drone.position
        for _ in range(CONTROL_HZ):
            fleet.set_manual_control(drone.drone_id, ManualControl(forward_mps=1, yaw_rate_rps=1))
            fleet.step()
        assert drone.position == pytest.approx(start, abs=0.001) and drone.yaw == pytest.approx(0, abs=0.001)

        fleet.execute(drone.drone_id, "takeoff", "TAKEOFF", {"altitude": 2})
        for i in range(2 * CONTROL_HZ):
            if i % 4 == 0:
                fleet.set_manual_control(drone.drone_id, ManualControl(up_mps=0.7, forward_mps=0.5, yaw_rate_rps=0.4))
            fleet.step()
        assert fleet.query(drone.drone_id, "takeoff")["status"] == "PREEMPTED"
        assert drone.position[0] > start[0] and drone.position[2] > 0.1 and drone.yaw < 0

        for _ in range(2 * CONTROL_HZ):
            fleet.step()
        assert drone.manual is None and drone.state()["status"] == "HOVERING"

        fleet.emergency_stop(drone.drone_id, "HOVER", pending_cmd_ids=["manual_late"])
        assert fleet.execute(drone.drone_id, "manual_late", "TAKEOFF", {"altitude": 3})["status"] == "PREEMPTED"
    finally:
        fleet.close()


def test_fleet_steps_when_contact_query_returns_none(monkeypatch: pytest.MonkeyPatch) -> None:
    fleet = Fleet(load_scene(None), ["uav_1"])
    monkeypatch.setattr(p, "getContactPoints", lambda **_: None)
    try:
        assert fleet.execute("uav_1", "takeoff", "TAKEOFF", {"altitude": 2})["status"] == "RUNNING"
        fleet.step()
        assert fleet.query("uav_1", "takeoff")["status"] == "RUNNING"
    finally:
        fleet.close()


def test_fleet_retries_kinematic_read_without_repeating_the_physics_step(monkeypatch: pytest.MonkeyPatch) -> None:
    fleet = Fleet(load_scene(None), ["uav_1"])
    read_pose = p.getBasePositionAndOrientation
    advance = p.stepSimulation
    attempts = 0
    advances = 0
    fail_persistently = False

    def read_with_fault(*args: Any, **kwargs: Any) -> Any:
        nonlocal attempts
        attempts += 1
        if attempts == 2 or fail_persistently:
            raise p.error("GetBasePositionAndOrientation failed.")
        return read_pose(*args, **kwargs)

    def count_steps(**kwargs: Any) -> Any:
        nonlocal advances
        advances += 1
        return advance(**kwargs)

    monkeypatch.setattr(p, "getBasePositionAndOrientation", read_with_fault)
    monkeypatch.setattr(p, "stepSimulation", count_steps)
    try:
        assert fleet.env is not None
        fleet.step()
        assert advances == fleet.env.step_counter == PHYSICS_HZ // CONTROL_HZ
        fail_persistently = True
        attempts = 0
        with pytest.raises(p.error, match="GetBasePositionAndOrientation failed") as fault:
            fleet.step()
        assert attempts == 2
        assert any("body_ids=" in note for note in fault.value.__notes__)
        assert any("uav_1" in note for note in fault.value.__notes__)
    finally:
        fleet.close()


def test_websocket_sends_cached_coverage_once_per_connection() -> None:
    fleet = Fleet(load_scene(None), ["uav_1"])
    sim = Simulation(fleet, camera.Camera(45), camera_hz=CONTROL_HZ)
    try:
        sim.step()
        with TestClient(create_app(sim, {})) as client, client.websocket_connect("/ws/telemetry") as socket:
            first = socket.receive_json()["payload_packets"]
            assert [entry["packet"]["type"] for entry in first] == ["camera_coverage"]
            assert socket.receive_json()["payload_packets"] == []
            with client.websocket_connect("/ws/telemetry") as newcomer:
                assert newcomer.receive_json()["payload_packets"] == first
            sim.step()
            while not (frame := socket.receive_json())["payload_packets"]:
                assert frame["sim_time"] < fleet.sim_time
            assert frame["payload_packets"][0]["packet"]["type"] == "camera_coverage"
            assert socket.receive_json()["payload_packets"] == []
    finally:
        fleet.close()


def test_gui_follow_switches_drones_and_retains_mouse_orbit(monkeypatch: pytest.MonkeyPatch) -> None:
    fleet = Fleet(load_scene(None), ["uav_1", "uav_2"])
    keys = {}
    view = {"yaw": 35.0, "pitch": -28.0, "distance": 5.0, "target": (0.0, 0.0, 0.0)}

    def set_view(distance: float, yaw: float, pitch: float, target: tuple[float, ...], **_: int) -> None:
        view.update(distance=distance, yaw=yaw, pitch=pitch, target=target)

    monkeypatch.setattr(p, "getKeyboardEvents", lambda **_: keys)
    monkeypatch.setattr(p, "resetDebugVisualizerCamera", set_view)
    monkeypatch.setattr(p, "getDebugVisualizerCamera", lambda **_: (
        *([None] * 8), view["yaw"], view["pitch"], view["distance"], view["target"],
    ))
    controls = GuiControls()
    try:
        controls.step(fleet)
        assert controls.drone_id == "uav_1"
        keys[ord("2")] = p.KEY_WAS_TRIGGERED
        controls.step(fleet)
        assert controls.drone_id == "uav_2"
        assert view["target"] == tuple(fleet.drones["uav_2"].observation[:3])

        keys.clear()
        keys[p.B3G_CONTROL] = p.KEY_IS_DOWN
        old_focus = view["target"]
        fleet.drones["uav_2"].observation[:3] = (4, 5, 6)
        view.update(yaw=-60.0, pitch=-12.0, distance=8.0)
        controls.step(fleet)
        assert view["target"] == old_focus

        keys.clear()
        controls.step(fleet)
        assert view == {"yaw": -60.0, "pitch": -12.0, "distance": 8.0, "target": (4.0, 5.0, 6.0)}
        keys[ord("9")] = p.KEY_WAS_TRIGGERED
        controls.step(fleet)
        assert controls.drone_id == "uav_2"
        keys.clear()
        keys[ord("0")] = p.KEY_WAS_TRIGGERED
        controls.step(fleet)
        assert controls.overview and view["target"] == (0, 0, 0)
    finally:
        fleet.close()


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


def test_camera_clips_wall_shadow_and_samples_open_ground_continuously() -> None:
    scene = load_scene(None)
    fleet = Fleet(scene, ["uav_1"])
    rgbd = camera.Camera(45, obstacles=scene.obstacles)

    def coverage(position: tuple[float, float, float], yaw: float) -> dict[str, Any]:
        assert fleet.client is not None
        _, packets = rgbd.capture(fleet.client, position, yaw, 0)
        return next(packet for packet in packets if packet["type"] == "camera_coverage")

    try:
        occluded = coverage((5, 1.8, 3), pi / 2)
        assert any(4.5 < x < 5.5 and y < 4 for x, y in occluded["ground_points"])
        assert not any(3 <= x <= 7 and y >= 4 for x, y in occluded["ground_points"])
        footprint = Polygon(occluded["footprint"])
        assert footprint.is_valid and footprint.covers(Point(5, 3.5))
        assert footprint.disjoint(Polygon(scene.obstacles[0].polygon))
        assert not footprint.covers(Point(5, 5.75))

        blocked = coverage((5, 3.3, 2), pi / 2)
        assert blocked["footprint"] == [] and blocked["ground_points"] == []

        open_ground = coverage((0, -2, 3.2), 0)
        cells = {tuple(point) for point in open_ground["ground_points"]}
        assert {(3.25 + 0.5 * i, y) for i in range(8) for y in (-2.75, -2.25, -1.75)} <= cells
    finally:
        fleet.close()


def test_footprint_error_preserves_camera_frame_and_simulation_step(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
) -> None:
    scene = load_scene(None)
    fleet = Fleet(scene, ["uav_1"])
    rgbd = camera.Camera(45, obstacles=scene.obstacles)
    simulation = Simulation(fleet, rgbd, camera_hz=CONTROL_HZ)

    def fail_footprint(*args: Any) -> list[tuple[float, float]]:
        raise GEOSException("TopologyException: failed to merge footprint")

    try:
        drone = fleet.drones["uav_1"]
        p.resetBasePositionAndOrientation(
            drone.body, (0, -1, 3.2), (0, 0, 0, 1), physicsClientId=fleet.client,
        )
        with monkeypatch.context() as patch:
            patch.setattr(rgbd, "_footprint", fail_footprint)
            simulation.step()
        frame = simulation.image("uav_1")
        snapshot = simulation.snapshot()
        packet = snapshot.coverage_packets[0][1]["packet"]
        assert packet["footprint"] == [] and packet["ground_points"]
        assert any(entry["packet"]["type"] == "vision_detection" for _, entry in snapshot.payload_packets)
        assert "相机可见外环计算失败" in caplog.text

        simulation.step()
        assert simulation.image("uav_1").timestamp > frame.timestamp
        assert simulation.snapshot().coverage_packets[0][1]["packet"]["footprint"]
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


def test_gui_camera_pauses_and_rtl_moves_without_waiting_for_yaw() -> None:
    fleet = Fleet(load_scene(None), ["uav_1"])
    # 使用 DIRECT 运行物理测试，仅开启 GUI 对应的采集调度策略。
    fleet.gui = True
    drone = fleet.drones["uav_1"]
    simulation = Simulation(fleet, camera.Camera(45), camera_hz=3)
    try:
        simulation.step()
        first = simulation.image(drone.drone_id)
        for _ in range(CONTROL_HZ):
            simulation.step()
        assert simulation.image(drone.drone_id) is first
        assert simulation.image(drone.drone_id, refresh=True) is first
        simulation.step()
        assert simulation.image(drone.drone_id).timestamp > first.timestamp
        assert not simulation.snapshot().coverage_packets

        p.resetBasePositionAndOrientation(
            drone.body, (3.0, 0, fleet.ground_offset + 1.5),
            p.getQuaternionFromEuler((0, 0, pi)), physicsClientId=fleet.client,
        )
        simulation.step()
        assert abs(drone.yaw) > 3.0
        start_x = drone.position[0]
        fleet.execute(drone.drone_id, "rtl-away", "RTL", {})
        assert drone.motion is not None and drone.motion.waypoints[0][:2] == drone.home[:2]
        cached = simulation.image(drone.drone_id)
        for _ in range(CONTROL_HZ // 2):
            simulation.step()
        assert drone.position[0] < start_x - 0.15
        assert simulation.image(drone.drone_id) is cached
        assert not simulation.snapshot().coverage_packets
        simulation.image(drone.drone_id, refresh=True)
        for _ in range(CONTROL_HZ // 2):
            simulation.step()
        assert simulation.image(drone.drone_id).timestamp > cached.timestamp
        assert not simulation.snapshot().coverage_packets
    finally:
        fleet.close()


def test_live_preview_accelerates_frames_without_extra_observations(monkeypatch: pytest.MonkeyPatch) -> None:
    fleet = Fleet(load_scene(None), ["uav_1", "uav_2"])
    rgbd = camera.Camera(45)
    simulation = Simulation(fleet, rgbd, camera_hz=3, preview_hz=8)
    capture = rgbd.capture
    samples: list[tuple[int, bool]] = []

    def track(*args: Any, observe: bool = True) -> Any:
        samples.append((fleet.tick, observe))
        return capture(*args, observe=observe)

    monkeypatch.setattr(rgbd, "capture", track)
    try:
        for _ in range(CONTROL_HZ):
            simulation.step()
        samples.clear()
        timestamps = {key: set() for key in fleet.drones}
        for _ in range(CONTROL_HZ):
            simulation.image("uav_1", refresh=True)
            simulation.image("uav_1", refresh=True)  # RGB 和深度请求共用渲染。
            simulation.step()
            for key, history in timestamps.items():
                history.add(simulation.image(key).timestamp)

        assert len(timestamps["uav_1"]) >= 8
        assert len(timestamps["uav_2"]) == 4  # 原有帧加 3 次后台观测。
        assert sum(observe for _, observe in samples) == 6
        assert len({tick for tick, _ in samples}) == len(samples)
    finally:
        fleet.close()


def test_native_drop_payload_holds_and_cancels_on_physics_ticks() -> None:
    fleet = Fleet(load_scene(None), ["uav_1"])
    drone_id = "uav_1"
    drone = fleet.drones[drone_id]
    params = {"point": {"x": 2, "y": 1, "z": 1.2, "yaw": 0.3}, "duration": 0.4}

    def execute(cmd: str, request: dict[str, Any] = params) -> dict[str, Any]:
        return fleet.execute(drone_id, cmd, "DROP_PAYLOAD", request)

    try:
        assert "DROP_PAYLOAD" not in drone.state()["capabilities"]
        assert execute("missing")["status"] == "FAILED"
        assert "cargo_dropper" in fleet.query(drone_id, "missing")["error"]
        state = fleet.configure_drone(drone_id, DroneConfiguration(payloads=["cargo_dropper"]))
        assert "DROP_PAYLOAD" in state["capabilities"]
        for cmd, target in [("outside", {"x": 99, "y": 0, "z": 1}), ("too-high", {"x": 2, "y": 1, "z": 99})]:
            assert execute(cmd, {"point": target})["status"] == "FAILED"
        assert execute("drop")["status"] == "RUNNING"
        assert execute("drop", {})["status"] == "RUNNING"
        first_hold = None
        previous = 0.0
        for _ in range(8 * CONTROL_HZ):
            fleet.step()
            result = fleet.query(drone_id, "drop")
            assert result["progress"] >= previous
            previous = result["progress"]
            if first_hold is None and 0.5 <= previous < 1:
                first_hold = fleet.sim_time
            if result["status"] != "RUNNING":
                break
        assert result["status"] == "SUCCEEDED", result
        assert first_hold is not None and fleet.sim_time - first_hold >= 0.4
        assert result["result"]["dropped"] is True and result["result"]["payload_name"] == "cargo_dropper"
        assert result["result"]["drop_pose"] == pytest.approx(params["point"], abs=0.12)
        assert execute("drop", {}) == result
        assert execute("empty")["status"] == "FAILED"

        fleet.configure_drone(drone_id, DroneConfiguration(payloads=["cargo_dropper"]))
        assert execute("cancel", {**params, "duration": 3})["status"] == "RUNNING"
        for _ in range(8 * CONTROL_HZ):
            fleet.step()
            if fleet.query(drone_id, "cancel")["progress"] > 0.5:
                break
        assert fleet.query(drone_id, "cancel")["progress"] > 0.5
        assert fleet.cancel(drone_id, "cancel") == {"cancelled": True, "drone_status": "HOVERING"}
        assert drone.motion is None and drone.hold == drone.position
        assert p.getBaseVelocity(drone.body, physicsClientId=fleet.client) == ((0, 0, 0), (0, 0, 0))
        cancelled = fleet.query(drone_id, "cancel")
        assert cancelled["status"] == "PREEMPTED" and "dropped" not in cancelled["result"]

        assert execute("emergency")["status"] == "RUNNING"
        assert fleet.emergency_stop(drone_id, "HOVER") == {"accepted": True}
        assert fleet.query(drone_id, "emergency")["status"] == "PREEMPTED"

        assert execute("collision", {"point": {"x": 4, "y": 4.2, "z": 1.2}})["status"] == "RUNNING"
        for _ in range(8 * CONTROL_HZ):
            fleet.step()
            collision = fleet.query(drone_id, "collision")
            if collision["status"] != "RUNNING":
                break
        assert (collision["status"], collision["error"]) == ("FAILED", "碰撞")
    finally:
        fleet.close()
