from collections import Counter
from math import dist, pi
from pathlib import Path

import pybullet as p
import pytest
from shapely import union_all
from shapely.geometry import LineString, Point, Polygon

from pybullet_sim.camera import Camera
from pybullet_sim.flight import CONTROL_HZ, Fleet
from pybullet_sim.persons import RADIUS, Persons
from pybullet_sim.scene import load_scene
from pybullet_sim.wire import FleetDroneConfiguration

SCENE = Path(__file__).resolve().parents[1] / "scenes" / "warehouse_security_80x80.json"


def test_warehouse_map_and_seeded_movement() -> None:
    scene = load_scene(SCENE)
    assert Polygon(scene.frame.geofence_polygon).bounds == (-70, -70, 70, 70)
    assert scene.persons is not None
    area = Polygon(scene.persons.polygon)
    assert area.bounds == (-40, -40, 40, 40)
    obstacles = union_all([Polygon(obstacle.polygon) for obstacle in scene.obstacles])
    assert all(obstacle.color is not None and obstacle.color[2] <= obstacle.color[0] for obstacle in scene.obstacles)
    assert all(2 <= obstacle.height <= 2.2 for obstacle in scene.obstacles if obstacle.obstacle_id.startswith("shelf"))
    for gate in (LineString([(-40, -4), (-40, 4)]), LineString([(40, -4), (40, 4)]),
                 LineString([(-4, -40), (4, -40)]), LineString([(-4, 40), (4, 40)])):
        assert obstacles.intersection(gate).length == 0
    assert "persons" not in scene.export_map()
    scene.persons.friendly_count = 2
    scene.persons.intruder_count = 4
    scene.persons.intruder_speed = 1.0
    fleet = Fleet(scene, ["test"], initial_positions={"test": (0, -49, 0)})
    try:
        persons = fleet.persons
        assert persons is not None
        initial = [person.position for person in persons.people]
        assert initial == [person.position for person in Persons(scene.persons, scene.obstacles).people]
        assert Counter(person.color for person in persons.people) == {"blue": 2, "red": 4}
        fleet.step()
        for person, start in zip(persons.people, initial, strict=True):
            path = LineString([start, *map(persons.xy, person.route)])
            assert area.covers(path.buffer(RADIUS))
            assert obstacles.distance(path) > RADIUS
            assert dist(start, person.position) == pytest.approx(person.speed / CONTROL_HZ)
        end = [person.position for person in persons.people]
        fleet.configure_fleet([FleetDroneConfiguration(drone_id="second")])
        assert [person.position for person in persons.people] == end
        for person in persons.people:
            position, _ = p.getBasePositionAndOrientation(person.body, physicsClientId=fleet.client)
            assert position == pytest.approx((*person.position, RADIUS))
    finally:
        fleet.close()


def test_one_rgbd_frame_reports_all_red_and_blue_balls() -> None:
    scene = load_scene(SCENE)
    assert scene.persons is not None
    scene.persons.friendly_count = scene.persons.intruder_count = 2
    fleet = Fleet(scene, ["test"], initial_positions={"test": (0, -49, 0)})
    try:
        assert fleet.persons is not None and fleet.client is not None
        for person, xy in zip(fleet.persons.people, [(-1.2, 4.5), (1.2, 4.5), (-1.1, 6), (1.1, 6)], strict=True):
            p.resetBasePositionAndOrientation(person.body, (*xy, RADIUS), (0, 0, 0, 1), physicsClientId=fleet.client)
        _, packets = Camera(45, obstacles=scene.obstacles, coverage=False).capture(fleet.client, (0, 0, 4.2), pi / 2, 1.0)
        assert Counter(packet["label"] for packet in packets) == {"blue_ball": 2, "red_ball": 2}
        assert all(set(packet) == {"type", "label", "pose", "confidence", "pixel_area", "frame_timestamp"}
                   and packet["type"] == "vision_detection" for packet in packets)
    finally:
        fleet.close()
