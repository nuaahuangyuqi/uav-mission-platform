from pydantic import BaseModel, ConfigDict, Field

DEFAULT_HOST = "192.168.10.1"
COMMAND_PORT = 8889
STATE_PORT = 8890


class TelloConfig(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False, json_schema_extra={"x-ump-advanced-config": True})

    drone_id: str = Field("tello_1", min_length=1, title="无人机 ID", description="平台中显示的单机编号。")
    host: str = Field(DEFAULT_HOST, min_length=1, title="飞控地址", description="相连 Wi-Fi 下的 Tello IPv4 地址。")
    command_port: int = Field(COMMAND_PORT, ge=1, le=65535, title="控制端口", description="Tello 接收 SDK 指令的 UDP 端口。")
    state_port: int = Field(STATE_PORT, ge=1, le=65535, title="状态端口", description="本机接收 Tello 遥测的 UDP 端口。")
    video_port: int = Field(11111, ge=1, le=65535, title="图传端口", description="本机接收 H.264 视频的 UDP 端口。")
    enable_video: bool = Field(True, title="启用图传", description="通过本机 ffmpeg 解码实时 RGB 图像。")
    keepalive_interval_sec: float = Field(
        5.0, gt=0, lt=15, title="保活间隔（秒）", description="控制通道空闲多久后发一次查询。建议保持 5 秒。",
    )
    default_speed_mps: float = Field(
        0.6, ge=0.1, le=1.0, title="默认航速（米/秒）", description="航点与返航指令的默认速度。",
    )
    home_x_m: float = Field(0.0, title="起飞点东坐标（米）", description="启动时本地坐标系的起飞点东向位置。")
    home_y_m: float = Field(0.0, title="起飞点北坐标（米）", description="启动时本地坐标系的起飞点北向位置。")
    home_yaw_rad: float = Field(
        0.0, title="起飞航向（弧度）", description="连接时的机头朝向，正东为零，逆时针为正。",
    )
    connect_timeout_sec: float = Field(
        4.0, gt=0, title="连接超时（秒）", description="进入 SDK 模式并收到首帧有效遥测的总时限。",
    )
    command_timeout_sec: float = Field(
        20.0, gt=0, title="指令超时（秒）", description="单条 SDK 指令等待回执的最长时限。",
    )
