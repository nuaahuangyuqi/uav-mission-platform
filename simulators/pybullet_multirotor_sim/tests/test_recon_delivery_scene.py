from pathlib import Path

import pybullet as p
import pytest
from shapely.geometry import Polygon

from pybullet_sim.camera import Camera
from pybullet_sim.flight import Fleet
from pybullet_sim.gui import GuiControls
from pybullet_sim.scene import load_scene

SCENE_PATH = Path(__file__).resolve().parents[1] / "scenes" / "recon_delivery_64x64.json"
DRONES = ["scout_1", "scout_2", "scout_3", "scout_4", "carrier_1", "carrier_2"]
PAYLOADS = {
    "scout_1": ["rgbd_camera"],
    "scout_2": ["rgbd_camera"],
    "scout_3": ["rgbd_camera"],
    "scout_4": ["rgbd_camera"],
    "carrier_1": ["cargo_dropper"],
    "carrier_2": ["cargo_dropper"],
}
INITIAL_POSITIONS = {
    "scout_1": (-20.0, -40.0, 0.0),
    "scout_2": (20.0, -40.0, 0.0),
    "scout_3": (-40.0, 20.0, 0.0),
    "scout_4": (40.0, 20.0, 0.0),
    "carrier_1": (-4.0, -40.0, 0.0),
    "carrier_2": (4.0, -40.0, 0.0),
}


@pytest.mark.parametrize(("position", "yaw"), [
    ((5.159245186081623, 7.266802827347139, 4.0010039543506775), -2.5617619047952815),
    ((6.211039605158968, 7.939201269973238, 4.000511301301548), -2.5515798031302697),
])
def test_camera_footprint_at_recorded_failure_poses(
    position: tuple[float, float, float], yaw: float,
) -> None:
    scene = load_scene(SCENE_PATH)
    fleet = Fleet(scene, ["scout_4"])
    camera = Camera(45, obstacles=scene.obstacles)
    try:
        assert fleet.client is not None
        x, y, z = position
        _, packets = camera.capture(fleet.client, (x, y, z + fleet.ground_offset), yaw, 0)
        footprint = Polygon(packets[0]["footprint"])
        assert footprint.is_valid and footprint.area > 0
    finally:
        fleet.close()


def test_recon_delivery_scene_6uav_capabilities_and_gui_tracking(monkeypatch) -> None:
    scene = load_scene(SCENE_PATH)
    assert len(scene.obstacles) >= 16
    assert len(scene.drop_zones) == 2
    exported = scene.export_map()
    assert "drop_zones" not in exported
    assert len(exported["obstacles"]) == len(scene.obstacles)

    fleet = Fleet(scene, DRONES, drone_payloads=PAYLOADS, initial_positions=INITIAL_POSITIONS)
    try:
        states = {state["drone_id"]: state for state in fleet.states()}
        assert set(states) == set(DRONES)
        for scout_id in DRONES[:4]:
            assert states[scout_id]["status"] == "IDLE"
            assert states[scout_id]["payloads"] == ["rgbd_camera"]
            assert "DROP_PAYLOAD" not in states[scout_id]["capabilities"]
        for carrier_id in DRONES[4:]:
            assert states[carrier_id]["status"] == "IDLE"
            assert states[carrier_id]["payloads"] == ["cargo_dropper"]
            assert "DROP_PAYLOAD" in states[carrier_id]["capabilities"]

        # 验证原有 1-6 单机跟踪与 0 全景视角切换逻辑在 6 机场景下保持完整可用。
        gui = GuiControls()
        events: dict[int, int] = {}
        cameras: list[tuple[float, float, float, tuple[float, float, float]]] = []
        monkeypatch.setattr(p, "getKeyboardEvents", lambda **_kwargs: dict(events))
        monkeypatch.setattr(
            p, "getDebugVisualizerCamera",
            lambda **_kwargs: (0, 0, 0, 0, 0, 0, 0, 0, 35.0, -28.0, 5.0, (0.0, 0.0, 0.0)),
        )
        monkeypatch.setattr(
            p, "resetDebugVisualizerCamera",
            lambda dist, yaw, pitch, target, **_kwargs: cameras.append((dist, yaw, pitch, tuple(target))),
        )
        for index, drone_id in enumerate(DRONES, start=1):
            events = {ord(str(index)): p.KEY_WAS_TRIGGERED}
            gui.step(fleet)
            assert gui.drone_id == drone_id
            assert not gui.overview
        events = {ord("0"): p.KEY_WAS_TRIGGERED}
        gui.step(fleet)
        assert gui.overview
        assert cameras[-1][0] >= 100.0
    finally:
        fleet.close()
