from itertools import combinations
from math import dist
from pathlib import Path

import pybullet as p
import pytest
from shapely.geometry import Point, Polygon, box

from pybullet_sim.flight import Fleet
from pybullet_sim.gui import GuiControls
from pybullet_sim.scene import load_scene
from pybullet_sim.wire import SKILLS

SCENE = Path(__file__).resolve().parents[1] / "scenes" / "survey_64x64.json"


def test_six_drone_survey_scene_and_gui_controls(monkeypatch: pytest.MonkeyPatch) -> None:
    scene = load_scene(SCENE)
    search = box(-32, -32, 32, 32)
    fence = Polygon(scene.frame.geofence_polygon)
    assert fence.bounds == (-60, -60, 60, 60)
    assert (scene.frame.min_alt, scene.frame.max_alt) == (0.5, 22.0)
    assert 16 <= len(scene.obstacles) <= 18
    assert all(search.covers(Polygon(obstacle.polygon)) for obstacle in scene.obstacles)
    assert min(obstacle.height for obstacle in scene.obstacles) == 2.5
    assert max(obstacle.height for obstacle in scene.obstacles) == 8.5

    positions = {
        "scout_1": (-20, -40, 0), "scout_2": (20, -40, 0),
        "scout_3": (-40, 20, 0), "scout_4": (40, 20, 0),
        "standby_1": (-4, -40, 0), "standby_2": (4, -40, 0),
    }
    payloads = {"standby_1": [], "standby_2": []}
    fleet = Fleet(scene, list(positions), initial_positions=positions, drone_payloads=payloads)
    try:
        fleet.step()
        for state in fleet.states():
            drone_id = state["drone_id"]
            x, y, z = positions[drone_id]
            assert fence.contains(Point(x, y)) and not search.covers(Point(x, y))
            assert state["home_pose"] == {"x": x, "y": y, "z": z, "yaw": 0}
            assert state["pose"] == pytest.approx(state["home_pose"], abs=0.001)
            assert state["status"] == "IDLE"
            assert state["payloads"] == payloads.get(drone_id, ["rgbd_camera"])
            assert state["capabilities"] == list(SKILLS)
        assert all(dist(first, second) >= 2 for first, second in combinations(positions.values(), 2))

        keys = {}
        view = (35.0, -28.0, 5.0, (0.0, 0.0, 0.0))

        def set_view(distance: float, yaw: float, pitch: float, target: tuple[float, ...], **_: int) -> None:
            nonlocal view
            view = yaw, pitch, distance, target

        monkeypatch.setattr(p, "getKeyboardEvents", lambda **_: keys)
        monkeypatch.setattr(p, "getDebugVisualizerCamera", lambda **_: (*([None] * 8), *view))
        monkeypatch.setattr(p, "resetDebugVisualizerCamera", set_view)
        controls = GuiControls()
        for index, drone_id in enumerate(positions, start=1):
            keys = {ord(str(index)): p.KEY_WAS_TRIGGERED}
            controls.step(fleet)
            assert controls.drone_id == drone_id
            assert view[-1] == tuple(fleet.drones[drone_id].observation[:3])
        keys = {ord("0"): p.KEY_WAS_TRIGGERED}
        controls.step(fleet)
        assert controls.overview
        assert view[2] == pytest.approx(120 * 0.92)
        assert view[3] == (0, 0, 0)
    finally:
        fleet.close()


@pytest.mark.parametrize(("positions", "message"), [
    ({"unknown": [0, 0, 0]}, "未知无人机"),
    ({"survey": [40, 0, 1]}, "起飞点 z 须为 0"),
    ({"survey": [0, 0, 0]}, "与障碍物重叠"),
    ({"survey": [40, 0, 0], "standby": [40, 0, 0]}, "与其他无人机起飞点重叠"),
])
def test_invalid_initial_positions_are_rejected(positions: dict[str, list[float]], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        Fleet(load_scene(SCENE), ["survey", "standby"], initial_positions=positions)
