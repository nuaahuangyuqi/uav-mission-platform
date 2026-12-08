import re
from dataclasses import dataclass
from urllib.parse import parse_qs, urlsplit

from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationInfo, field_validator

from ump.core.models.geo import GeoOrigin


@dataclass(frozen=True)
class SshConnection:
    user: str
    host: str
    port: int
    device: str
    baud: int | None


def parse_ssh_url(url: str) -> SshConnection:
    if not url.startswith("ssh://") or any(character.isspace() for character in url):
        raise ValueError("SSH 地址须为 ssh://user@host[:port]")
    try:
        address = urlsplit(url)
        port = address.port if address.port is not None else 22
        query = parse_qs(address.query, keep_blank_values=True, strict_parsing=True)
    except ValueError as exc:
        raise ValueError("SSH 地址端口或查询参数不合法") from exc
    user, host = address.username, address.hostname
    if (not user or not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]*", user)
            or not host or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.:%-]*|:[0-9a-f:]+", host)
            or address.password is not None or address.fragment or not 1 <= port <= 65535
            or address.netloc.endswith(":")):
        raise ValueError("SSH 地址须为 ssh://user@host[:port]，密码请填写在单独的 SSH 登录密码字段")
    device = address.path
    if device and (
        not re.fullmatch(r"/dev/(?:[a-zA-Z0-9_.:+-]+/)*[a-zA-Z0-9_.:+-]+", device)
        or any(part in {".", ".."} for part in device.split("/"))
    ):
        raise ValueError("SSH 串口须为 /dev/ 下的设备路径")
    rates = query.get("baud", [])
    if query and (set(query) != {"baud"} or len(rates) != 1 or not re.fullmatch(r"[1-9][0-9]*", rates[0])):
        raise ValueError("SSH 查询参数只支持一个正整数 baud")
    return SshConnection(user, host, port, device, int(rates[0]) if rates else None)


def split_connection_url(url: str) -> tuple[str, str, int]:
    if url.startswith("ssh://"):
        ssh = parse_ssh_url(url)
        return "ssh", url.removeprefix("ssh://"), ssh.port
    scheme, _, address = url.partition(":")
    endpoint, separator, number = address.rpartition(":")
    if scheme not in {"udpout", "udpin", "tcp", "serial"} or not separator or not endpoint:
        raise ValueError("连接地址须为 udpout、udpin、tcp、serial 或 ssh:// 格式")
    if not number.isdecimal() or int(number) <= 0:
        raise ValueError("端口或波特率须为正整数")
    rate = int(number)
    if scheme == "serial" and not endpoint.startswith("/dev/"):
        raise ValueError("串口路径须位于 /dev/")
    if scheme != "serial" and rate > 65535:
        raise ValueError("网络端口须在 1–65535 之间")
    return scheme, endpoint, rate


class Px4MavlinkConfig(BaseModel):
    model_config = ConfigDict(title="PX4 MAVLink 连接配置", allow_inf_nan=False, hide_input_in_errors=True)

    drone_id: str = Field(default="uav_1", min_length=1, title="无人机编号", description="平台内唯一的机号。")
    connection_url: str = Field(
        default="udpout:127.0.0.1:14540", title="MAVLink 连接地址",
        description=(
            "例如 udpout:<ip>:14540、udpin:0.0.0.0:14550、tcp:<ip>:5760、"
            "serial:/dev/tty.usbserial-xxx:57600 或 ssh://user@<ip>。"
            "SSH 默认端口 22，自动探测串口和波特率。"
            "可指定 ssh://user@<ip>:22/dev/ttyACM0?baud=921600。"
            "密码登录请填写下方字段，公钥登录可留空。"
        ),
    )
    ssh_password: SecretStr = Field(
        default_factory=lambda: SecretStr(""), exclude=True, title="SSH 登录密码",
        description="仅用于本次 SSH 连接。使用公钥登录时留空。",
    )
    target_system: int | None = Field(
        default=None, ge=1, le=255, title="飞控系统编号",
        description="留空绑定首个 PX4 飞控心跳。多机共用串口或路由链路时填写目标系统编号以过滤其他飞控。",
    )
    offboard_hz: float = Field(
        default=15.0, ge=3.0, le=50.0, title="设定点频率（赫兹）",
        description="局域网默认 15 赫兹。低速数传可调为 5–10 赫兹。",
    )
    default_speed: float = Field(
        default=3.0, gt=0.1, le=20.0, title="默认飞行速度（米每秒）",
        description="未指定速度时使用的目标推进速度。",
    )
    connect_timeout_sec: float = Field(
        default=5.0, gt=0, title="连接超时（秒）", description="建立链路并收到首份可用遥测的等待上限。",
    )
    command_timeout_sec: float = Field(
        default=120.0, gt=0, title="指令超时（秒）", description="有限时长指令的逻辑时间上限。",
    )
    payloads: list[str] = Field(default_factory=list, title="挂载载荷", description="向平台声明的本机载荷名称。")
    wire_geo_origin: GeoOrigin | None = Field(
        default=None, title="飞控大地原点",
        description="室外可手动指定飞控本地坐标原点。留空采用飞控的位置原点、返航点或解锁前首帧全局定位。",
    )

    @field_validator("connection_url")
    @classmethod
    def validate_connection_url(cls, url: str) -> str:
        split_connection_url(url)
        return url

    @field_validator("ssh_password")
    @classmethod
    def validate_ssh_password(cls, password: SecretStr, info: ValidationInfo) -> SecretStr:
        value = password.get_secret_value()
        if value and not info.data.get("connection_url", cls.model_fields["connection_url"].default).startswith("ssh://"):
            raise ValueError("SSH 登录密码只适用于 ssh:// 连接")
        if any(character in value for character in "\r\n\0"):
            raise ValueError("SSH 登录密码不能含有换行或空字符")
        return password
