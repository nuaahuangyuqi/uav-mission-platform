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
from scipy.ndimage import label

from .scene import XYZ

WIDTH, HEIGHT = 160, 120
HFOV = 60.0
NEAR, FAR = 0.05, 30.0
MIN_RED_PIXELS = 12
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
    def __init__(self, pitch_deg: float, *, width: int = WIDTH, height: int = HEIGHT, gui: bool = False) -> None:
        self.pitch_deg = pitch_deg
        self.width, self.height = width, height
        self.center = np.array((width / 2, height / 2))
        self.focal = width / (2 * tan(radians(HFOV) / 2))
        self.vfov = degrees(2 * atan(height / (2 * self.focal)))
        self.projection = p.computeProjectionMatrixFOV(self.vfov, width / height, NEAR, FAR)
        self.renderer = p.ER_BULLET_HARDWARE_OPENGL if gui else p.ER_TINY_RENDERER
        self._corner_pixels = np.array(((0, 0), (width, 0), (width, height), (0, height)))
        # 分辨率改变时保持与旧相机接近的地面采样密度。
        dx, dy = max(1, round(width / 24)), max(1, round(height / 18))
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
            packets.append(self._ground_coverage(eye, forward, right, up, depth))
            hit = _red_centroid(rgb, depth)
            if hit is not None:
                u, v, distance, area = hit
                dx, dy = (np.array((u + 0.5, v + 0.5)) - self.center) / self.focal
                camera_ray = forward + dx * right - dy * up
                x, y, z = map(float, eye + distance * camera_ray)
                packets.append({
                    "type": "vision_detection", "label": "red_ball",
                    "pose": {"x": x, "y": y, "z": z},
                    "confidence": min(0.99, 0.55 + area / 300), "pixel_area": area,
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

        corners = rays(self._corner_pixels)
        horizontal = np.linalg.norm(corners[:, :2], axis=1)
        ground_distance = np.divide(
            eye[2] * horizontal, -corners[:, 2], out=np.full(4, FAR), where=corners[:, 2] < -1e-9,
        )
        footprint = eye[:2] + (np.minimum(ground_distance, FAR) / horizontal)[:, None] * corners[:, :2]
        # 深度沿光轴量度。只反投影第一处可见表面，墙背后的地面不会落入采样。
        samples = depth[self._sample_indices]
        valid = samples < FAR - 1e-3
        points = eye + samples[valid, None] * rays(self._sample_pixels[valid])
        ground = points[(points[:, 2] >= -0.2) & (points[:, 2] <= 0.45), :2]
        cells = np.unique(np.floor(ground / COVERAGE_CELL_M), axis=0)
        return {
            "type": "camera_coverage", "footprint": footprint.tolist(),
            "ground_points": ((cells + 0.5) * COVERAGE_CELL_M).tolist(), "cell_size_m": COVERAGE_CELL_M,
        }


def _jpeg(pixels: NDArray[np.uint8]) -> bytes:
    buffer = BytesIO()
    Image.fromarray(pixels).save(buffer, format="JPEG", quality=85)
    return buffer.getvalue()


def _red_centroid(
    rgb: NDArray[np.uint8], depth: NDArray[np.float64],
) -> tuple[float, float, float, int] | None:
    red, green, blue = rgb.transpose(2, 0, 1)
    mask = (red >= 100) & (green < 65) & (blue < 65)
    if np.count_nonzero(mask) < MIN_RED_PIXELS:
        return None
    regions, _ = label(mask)
    areas = np.bincount(regions[mask])
    largest = int(areas.argmax())
    area = int(areas[largest])
    if area < MIN_RED_PIXELS:
        return None
    ys, xs = np.nonzero(regions == largest)
    u, v = float(xs.mean()), float(ys.mean())
    # 只用连通域里质心邻近的像素，避免把边缘处的背景深度带进结果。
    near_center = (np.abs(xs - u) <= 2.5) & (np.abs(ys - v) <= 2.5)
    samples = depth[ys[near_center], xs[near_center]]
    samples = samples[(samples >= NEAR) & (samples < FAR)]
    if not samples.size:
        return None
    return u, v, float(np.median(samples)), area
