from collections.abc import Sequence
from dataclasses import dataclass
from functools import cached_property
from io import BytesIO
from logging import getLogger
from math import atan, cos, degrees, radians, sin, tan
from typing import Any

import numpy as np
import pybullet as p
from numpy.typing import NDArray
from PIL import Image
from scipy.ndimage import find_objects, label
from shapely import prepare
from shapely.errors import GEOSException
from shapely.geometry import LineString, Point, Polygon

from .camera_visibility import OBSTACLE_TOLERANCE_M, clip_footprint, visible_points
from .scene import XY, XYZ, Obstacle

WIDTH, HEIGHT = 160, 120
HFOV = 60.0
NEAR, FAR = 0.05, 30.0
MIN_BALL_PIXELS = 12
MIN_DROP_ZONE_PIXELS = 18
COVERAGE_CELL_M = 0.5
LOGGER = getLogger(__name__)


@dataclass(frozen=True)
class CameraFrame:
    rgb: NDArray[np.uint8]
    depth_gray: NDArray[np.uint8]
    timestamp: float

    @cached_property
    def rgb_jpeg(self) -> bytes:
        return _jpeg(self.rgb)

    @cached_property
    def depth_jpeg(self) -> bytes:
        return _jpeg(self.depth_gray)


class Camera:
    def __init__(
        self, pitch_deg: float, *, width: int = WIDTH, height: int = HEIGHT, gui: bool = False,
        obstacles: Sequence[Obstacle] = (), coverage: bool = True,
    ) -> None:
        self.pitch_deg = pitch_deg
        self.width, self.height = width, height
        self.center = np.array((width / 2, height / 2))
        self.focal = width / (2 * tan(radians(HFOV) / 2))
        self.coverage = coverage
        self.vfov = degrees(2 * atan(height / (2 * self.focal)))
        self.projection = p.computeProjectionMatrixFOV(self.vfov, width / height, NEAR, FAR)
        self.renderer = p.ER_BULLET_HARDWARE_OPENGL if gui else p.ER_TINY_RENDERER
        self._obstacles = tuple((
            Polygon(obstacle.polygon).buffer(OBSTACLE_TOLERANCE_M, join_style="mitre"),
            obstacle.height + OBSTACLE_TOLERANCE_M,
        ) for obstacle in obstacles)
        for polygon, _ in self._obstacles:
            prepare(polygon)
        dx = dy = 2
        v, u = np.mgrid[dy // 2:height:dy, dx // 2:width:dx]
        self._sample_indices = (v.ravel(), u.ravel())
        self._sample_pixels = np.column_stack((u.ravel(), v.ravel())) + 0.5

    def info(self, timestamp: float) -> dict[str, int | float]:
        return {
            "width": self.width, "height": self.height, "hfov_deg": HFOV, "pitch_deg": self.pitch_deg,
            "vfov_deg": self.vfov, "fx": self.focal, "fy": self.focal,
            "cx": self.width / 2, "cy": self.height / 2,
            "near": NEAR, "far": FAR, "timestamp": timestamp,
        }

    def capture(
        self, client: int, position: XYZ, yaw: float, timestamp: float, *, observe: bool = True,
    ) -> tuple[CameraFrame, list[dict[str, Any]]]:
        pitch = radians(self.pitch_deg)
        forward = np.array((cos(pitch) * cos(yaw), cos(pitch) * sin(yaw), -sin(pitch)))
        right = np.array((sin(yaw), -cos(yaw), 0.0))
        up = np.cross(right, forward)
        eye = np.asarray(position) + (0.28 * cos(yaw), 0.28 * sin(yaw), 0.12)
        view = p.computeViewMatrix(eye, eye + forward, up)
        options = dict(
            viewMatrix=view, projectionMatrix=self.projection,
            flags=p.ER_NO_SEGMENTATION_MASK, physicsClientId=client,
        )
        try:
            _, _, rgba, buffer, _ = p.getCameraImage(self.width, self.height, renderer=self.renderer, **options)
        except (p.error, RuntimeError) as exc:
            if self.renderer == p.ER_TINY_RENDERER:
                raise
            LOGGER.warning("OpenGL 相机渲染失败，切换至 TinyRenderer：%s", exc)
            self.renderer = p.ER_TINY_RENDERER
            _, _, rgba, buffer, _ = p.getCameraImage(self.width, self.height, renderer=self.renderer, **options)
        rgb = np.asarray(rgba, dtype=np.uint8).reshape(self.height, self.width, 4)[..., :3]
        # OpenGL 深度是非线性的，换算得到沿光轴的米制深度。
        raw = np.asarray(buffer, dtype=float).reshape(self.height, self.width)
        depth = FAR * NEAR / (FAR - (FAR - NEAR) * raw)
        packets = []
        if observe:
            if self.coverage:
                packets.append(self._ground_coverage(eye, forward, right, up, depth))
            for target_label, hit in _detections(rgb, depth):
                u, v, distance, area = hit
                dx, dy = (np.array((u + 0.5, v + 0.5)) - self.center) / self.focal
                camera_ray = forward + dx * right - dy * up
                x, y, z = map(float, eye + distance * camera_ray)
                if target_label == "drop_zone" and not -0.2 <= z <= 0.5:
                    continue
                if not visible_points(eye, np.array([(x, y, z)]), self._obstacles)[0]:
                    continue
                packets.append({
                    "type": "vision_detection", "label": target_label,
                    "pose": {"x": x, "y": y, "z": z},
                    "confidence": min(0.99, 0.55 + area / 300), "pixel_area": area,
                    "frame_timestamp": timestamp,
                })
        gray = (255 * (1 - np.clip(depth / 12.0, 0, 1))).astype(np.uint8)
        rgb.setflags(write=False)
        gray.setflags(write=False)
        return CameraFrame(rgb, gray, timestamp), packets

    def _ground_coverage(
        self, eye: NDArray[np.float64], forward: NDArray[np.float64], right: NDArray[np.float64],
        up: NDArray[np.float64], depth: NDArray[np.float64],
    ) -> dict[str, Any]:
        def rays(pixels: NDArray[np.float64]) -> NDArray[np.float64]:
            u, v = ((pixels - self.center) / self.focal).T
            return forward + u[:, None] * right - v[:, None] * up

        samples = depth[self._sample_indices]
        valid = (samples >= NEAR) & (samples < FAR - 1e-3)
        points = eye + samples[valid, None] * rays(self._sample_pixels[valid])
        ground = points[(points[:, 2] >= -0.10) & (points[:, 2] <= 0.12), :2]
        ground = ground[np.linalg.norm(ground - eye[:2], axis=1) <= FAR]
        cells = (np.unique(np.floor(ground / COVERAGE_CELL_M + 1e-6), axis=0) + 0.5) * COVERAGE_CELL_M
        centers = np.column_stack((cells, np.zeros(len(cells))))
        cells = cells[visible_points(eye, centers, self._obstacles)]
        try:
            footprint = self._footprint(eye, forward, right, up)
        except GEOSException as exc:
            # 外环用于显示。该帧的深度覆盖格和目标检测仍可独立使用。
            LOGGER.warning("相机可见外环计算失败 eye=%s forward=%s error=%s", eye.tolist(), forward.tolist(), exc)
            footprint = []
        return {
            "type": "camera_coverage", "footprint": footprint,
            "ground_points": cells.tolist(), "cell_size_m": COVERAGE_CELL_M,
        }

    def _footprint(
        self, eye: NDArray[np.float64], forward: NDArray[np.float64], right: NDArray[np.float64],
        up: NDArray[np.float64],
    ) -> list[XY]:
        if eye[2] <= 0:
            return []
        # 用视锥的竖直截面与 z=0 求交，兼顾上缘越过地平线和相机直视地面的情况。
        half_v = self.height / (2 * self.focal)
        depth = np.array((NEAR, FAR, FAR, NEAR))
        slope = np.array((-half_v, -half_v, half_v, half_v))
        offsets = depth * (up[2] - slope * forward[2])
        heights = eye[2] + depth * (forward[2] + slope * up[2])
        section = Polygon(np.column_stack((offsets, heights)))
        ground = section.intersection(LineString(((-2 * FAR, 0), (2 * FAR, 0))))
        if ground.length <= 1e-9:
            return []
        near, _, far, _ = ground.bounds
        distances = np.array((near, near, far, far))
        half_width = (distances * up[2] - eye[2] * forward[2]) * self.width / (2 * self.focal)
        heading = np.array((-right[1], right[0]))
        corners = (eye[:2] + distances[:, None] * heading
                   + (half_width * (-1, 1, 1, -1))[:, None] * right[:2])
        view = Polygon(corners)
        if np.any(np.linalg.norm(corners - eye[:2], axis=1) > FAR):
            view = view.intersection(Point(eye[:2]).buffer(FAR))
        if not isinstance(view, Polygon):
            return []
        return clip_footprint(view, eye, heading, right[:2], self._obstacles, FAR)


def _jpeg(pixels: NDArray[np.uint8]) -> bytes:
    buffer = BytesIO()
    Image.fromarray(pixels).save(buffer, format="JPEG", quality=85)
    return buffer.getvalue()


Centroid = tuple[float, float, float, int]


def _detections(
    rgb: NDArray[np.uint8], depth: NDArray[np.float64],
) -> list[tuple[str, Centroid]]:
    red, green, blue = rgb.transpose(2, 0, 1)
    detections = [
        (name, hit)
        for name, mask in (
            ("red_ball", (red >= 100) & (green < 65) & (blue < 65)),
            ("blue_ball", (blue >= 100) & (green < 65) & (red < 65)),
        )
        for hit in _components_centroids(mask, depth)
    ]
    drop_zone = _drop_zone_centroid(rgb, depth)
    if drop_zone is not None:
        detections.append(("drop_zone", drop_zone))
    return detections


def _drop_zone_centroid(
    rgb: NDArray[np.uint8], depth: NDArray[np.float64],
) -> Centroid | None:
    red, green, blue = rgb.transpose(2, 0, 1)
    # 阴影会整体压低琥珀色的亮度，仍可用红蓝差与绿红比例识别色块。
    mask = ((red >= 130) & (green >= 95) & (blue <= 65) & (red.astype(np.int16) - blue >= 100)
            & (1.5 * green >= red) & (green <= red))
    return max(_components_centroids(mask, depth, MIN_DROP_ZONE_PIXELS), key=lambda hit: hit[3], default=None)


def _components_centroids(
    mask: NDArray[np.bool_], depth: NDArray[np.float64], min_pixels: int = MIN_BALL_PIXELS,
) -> list[Centroid]:
    if np.count_nonzero(mask) < min_pixels:
        return []
    regions, _ = label(mask)
    areas = np.bincount(regions[mask])
    hits = []
    for region, bounds in enumerate(find_objects(regions), start=1):
        area = int(areas[region])
        if area < min_pixels:
            continue
        y_slice, x_slice = bounds
        ys, xs = np.nonzero(regions[bounds] == region)
        ys += y_slice.start
        xs += x_slice.start
        u, v = float(xs.mean()), float(ys.mean())
        # 只用连通域里质心邻近的像素，避免把边缘处的背景深度带进结果。
        near_center = (np.abs(xs - u) <= 2.5) & (np.abs(ys - v) <= 2.5)
        samples = depth[ys[near_center], xs[near_center]]
        samples = samples[(samples >= NEAR) & (samples < FAR)]
        if samples.size:
            hits.append((u, v, float(np.median(samples)), area))
    return hits
