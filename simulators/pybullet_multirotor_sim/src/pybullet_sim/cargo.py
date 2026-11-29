from dataclasses import dataclass, field
from math import radians
from typing import Any

import numpy as np
import pybullet as p
from numpy.typing import NDArray

from .scene import XYZ

BOX_HALF_EXTENTS = (0.09, 0.09, 0.075)
ROPE_LENGTH = 0.45
ROPE_SEGMENTS = 5
SWING_LIMIT = radians(20)
MAX_FALL_SECONDS = 2.5
GROUND_BOX_HEIGHT = 0.14
ZERO = (0.0, 0.0, 0.0)


@dataclass
class Cargo:
    position: XYZ
    body: int = -1
    rope: list[int] = field(default_factory=list)
    orientation: tuple[float, float, float, float] = (0.0, 0.0, 0.0, 1.0)
    velocity: XYZ = ZERO
    angular_velocity: XYZ = ZERO
    swing: NDArray[np.float64] = field(default_factory=lambda: np.zeros(2))
    swing_speed: NDArray[np.float64] = field(default_factory=lambda: np.zeros(2))
    previous_velocity: NDArray[np.float64] = field(default_factory=lambda: np.zeros(2))
    drop_pose: dict[str, float] | None = None
    landing_result: dict[str, Any] | None = None
    elapsed: float = 0.0
    settled_for: float = 0.0

    def spawn(self, client: int, aircraft: list[int]) -> None:
        released = self.drop_pose is not None
        self.rope = []
        visual = p.createVisualShape(
            p.GEOM_BOX, halfExtents=BOX_HALF_EXTENTS, rgbaColor=(0.10, 0.62, 0.95, 1), physicsClientId=client,
        )
        shape = (
            p.createCollisionShape(p.GEOM_BOX, halfExtents=BOX_HALF_EXTENTS, physicsClientId=client)
            if released else -1
        )
        self.body = p.createMultiBody(
            baseMass=0.15 if released else 0.0, baseCollisionShapeIndex=shape, baseVisualShapeIndex=visual,
            basePosition=self.position, baseOrientation=self.orientation, physicsClientId=client,
        )
        if released:
            p.changeDynamics(
                self.body, -1, lateralFriction=0.8, restitution=0.15,
                ccdSweptSphereRadius=0.06, contactProcessingThreshold=0.0, physicsClientId=client,
            )
            p.resetBaseVelocity(self.body, self.velocity, self.angular_velocity, physicsClientId=client)
            # 货箱与场地接触，由飞控管理的机体不受货箱碰撞干扰。
            for drone in aircraft:
                for link in range(-1, p.getNumJoints(drone, physicsClientId=client)):
                    p.setCollisionFilterPair(self.body, drone, -1, link, 0, physicsClientId=client)
            return

        bead = p.createVisualShape(p.GEOM_SPHERE, radius=0.014, rgbaColor=(0.12, 0.14, 0.16, 1),
                                   physicsClientId=client)
        self.rope = [p.createMultiBody(baseVisualShapeIndex=bead, basePosition=(0, 0, -1), physicsClientId=client)
                     for _ in range(ROPE_SEGMENTS)]

    def remove(self, client: int) -> None:
        for body in [self.body, *self.rope]:
            p.removeBody(body, physicsClientId=client)
        self.rope.clear()

    def follow(
        self, client: int, anchor: XYZ, velocity: NDArray[np.float64], yaw: float, dt: float,
    ) -> None:
        # 把加速度当作单摆的水平激励，放绳过程给箱底留出地面间隙。
        acceleration = (velocity[:2] - self.previous_velocity) / dt
        self.previous_velocity = velocity[:2].copy()
        self.swing_speed += dt * (-9.81 / ROPE_LENGTH * np.sin(self.swing) - 4.0 * self.swing_speed
                                  - acceleration / ROPE_LENGTH)
        swing = self.swing + dt * self.swing_speed
        self.swing = np.clip(swing, -SWING_LIMIT, SWING_LIMIT)
        self.swing_speed[swing != self.swing] = 0.0
        half_height = BOX_HALF_EXTENTS[2]
        pay_out = float(np.clip((anchor[2] - 2 * half_height) / (1.5 * ROPE_LENGTH), 0.0, 1.0))
        length = ROPE_LENGTH * pay_out**2 * (3 - 2 * pay_out)
        horizontal = np.sin(self.swing) * length
        vertical = float(np.sqrt(length**2 - horizontal @ horizontal))
        x, y = anchor[:2] + horizontal
        z = max(half_height, anchor[2] - vertical - half_height)
        position = (float(x), float(y), z)
        self.velocity = tuple((new - old) / dt for new, old in zip(position, self.position, strict=True))
        self.position = position
        self.orientation = p.getQuaternionFromEuler((0, 0, yaw))
        p.resetBasePositionAndOrientation(self.body, self.position, self.orientation, physicsClientId=client)
        for index, body in enumerate(self.rope, start=1):
            fraction = index / (ROPE_SEGMENTS + 1)
            point = (anchor[0] + fraction * horizontal[0], anchor[1] + fraction * horizontal[1],
                     anchor[2] - fraction * vertical) if length > 0.02 else (0, 0, -1)
            p.resetBasePositionAndOrientation(body, point, (0, 0, 0, 1), physicsClientId=client)

    def release(self, client: int, pose: dict[str, float], aircraft: list[int]) -> None:
        self.drop_pose = pose
        self.remove(client)
        self.spawn(client, aircraft)

    def fall(self, client: int, dt: float) -> dict[str, float] | None:
        if self.landing_result is not None:
            return None
        self.position, self.orientation = p.getBasePositionAndOrientation(self.body, physicsClientId=client)
        self.velocity, self.angular_velocity = p.getBaseVelocity(self.body, physicsClientId=client)
        self.elapsed += dt
        x, y, z = self.position
        if np.linalg.norm(self.velocity) < 0.06 and z <= GROUND_BOX_HEIGHT:
            self.settled_for += dt
        else:
            self.settled_for = 0.0
        if self.settled_for + 1e-9 < 0.25 and self.elapsed + 1e-9 < MAX_FALL_SECONDS:
            return None
        return {"x": x, "y": y, "z": z, "yaw": p.getEulerFromQuaternion(self.orientation)[2]}
