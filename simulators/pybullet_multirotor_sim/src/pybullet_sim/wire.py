from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

SKILLS = ("TAKEOFF", "GOTO", "HOVER", "RTL", "LAND")
DROP_PAYLOAD = "DROP_PAYLOAD"
CARGO_DROPPER = "cargo_dropper"
CACHE_LIMIT = 200
Status = Literal["RUNNING", "SUCCEEDED", "FAILED", "PREEMPTED"]
StopMode = Literal["HOVER", "RTL"]


class Params(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False, extra="forbid")


class Takeoff(Params):
    altitude: float = Field(gt=0)


class Waypoint(Params):
    x: float
    y: float
    z: float = Field(ge=0)
    yaw: float | None = None


class Goto(Waypoint):
    speed: float = Field(default=4.0, gt=0)


class DropPayload(Params):
    point: Waypoint
    duration: float = Field(default=1.0, ge=0)
    speed: float = Field(default=4.0, gt=0)
    payload_name: str = CARGO_DROPPER


class Hover(Params):
    duration: float | None = Field(default=None, ge=0)


class ReturnHome(Params):
    return_altitude: float | None = Field(default=None, gt=0)


class ManualControl(Params):
    forward_mps: float = Field(0.0, ge=-3.5, le=3.5)
    right_mps: float = Field(0.0, ge=-3.5, le=3.5)
    up_mps: float = Field(0.0, ge=-1.6, le=2.2)
    yaw_rate_rps: float = Field(0.0, ge=-2.0, le=2.0)

    @property
    def moving(self) -> bool:
        return any((self.forward_mps, self.right_mps, self.up_mps, self.yaw_rate_rps))


class GroundPose(Params):
    x: float
    y: float
    z: float = 0.0
    yaw: float | None = None

    @field_validator("z")
    @classmethod
    def require_ground(cls, z: float) -> float:
        if z != 0.0:
            raise ValueError("初始起飞点 z 须为 0")
        return z


class DroneConfiguration(Params):
    initial_pose: GroundPose | None = None
    payloads: list[str] | None = None
    battery_pct: float = Field(default=100.0, ge=0, le=100)


class FleetDroneConfiguration(DroneConfiguration):
    drone_id: str = Field(min_length=1)


class FleetConfiguration(BaseModel):
    drones: list[FleetDroneConfiguration]
    replace: bool = False


class CommandId(BaseModel):
    cmd_id: str = Field(min_length=1)


class ExecuteRequest(CommandId):
    skill_name: str
    params: dict[str, Any]


class EmergencyRequest(BaseModel):
    mode: StopMode
    pending_cmd_ids: list[str] = Field(default_factory=list)


class Command(BaseModel):
    cmd_id: str
    status: Status = "RUNNING"
    progress: float = 0.0
    result: dict[str, Any] = Field(default_factory=dict)
    error: str | None = None
