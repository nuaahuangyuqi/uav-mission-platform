# PX4 原生 MAVLink 适配器

适配器通过 MAVLink v2 接收 PX4 遥测，并提供 `TAKEOFF`、`GOTO`、`HOVER`、`RTL` 和 `LAND`。在控制台的机群连接配置中选择「PX4 原生 MAVLink 适配器」，每架飞机填写独立的 `drone_id` 和连接参数。API 入口为 `POST /api/drones/connect`，在 `drones[].plugin_id` 填 `px4_mavlink_adapter`，在 `drones[].config` 填插件配置。

## Mac 接入 Ubuntu PX4 SITL

在仓库根目录启动平台，使用 1× 的 `MonotonicClock`。当前平台配置用 `UMP_CLOCK_MODE=realtime` 选择这个时钟。

```bash
UMP_CLOCK_MODE=realtime UMP_AUTO_CONNECT_SIM=0 \
  /opt/homebrew/Caskroom/miniforge/base/envs/ump/bin/python \
  -m uvicorn ump.main:app --host 127.0.0.1 --port 8000
```

| Ubuntu 侧的端点 | Mac 侧的 `connection_url` |
| --- | --- |
| PX4 或 MAVLink 路由在 Ubuntu 的 UDP 14540 上接收 | `udpout:<ubuntu_ip>:14540` |
| PX4 或路由向 Mac 的 UDP 14540 发送 | `udpin:0.0.0.0:14540` |
| TCP 路由在 Ubuntu 的 5760 上监听 | `tcp:<ubuntu_ip>:5760` |

PX4 SITL 默认把 Offboard 遥测发往远端的 UDP 14540。若选择 `udpout`，请以 Ubuntu 的实际接收端口为准。默认实例常用的 PX4 本地端口为 14580。跨机器使用时，在 SITL 或 MAVLink 路由上配置 Mac 的地址和双向链路。参见 [PX4 仿真端口说明](https://docs.px4.io/main/en/simulation/#default-px4-mavlink-udp-ports)。

本地 UDP 飞控桩覆盖 8 项准入门禁、两种坐标对齐和人工接管。设置 `PX4_MAVLINK_URL` 可选择单独的外部 SITL 用例，执行起飞、移动和降落。测试地址应指向专用仿真实例。

```bash
PX4_MAVLINK_URL=udpout:192.168.1.20:14540 \
  /opt/homebrew/Caskroom/miniforge/base/envs/ump/bin/pytest \
  backend/tests/test_m24_px4_mavlink_adapter.py -q -k external_px4_sitl
```

## 真机数传与卸桨台架检查

- USB 数传填写实际串口和两端匹配的波特率，例如 `serial:/dev/tty.usbserial-xxx:57600`。Wi-Fi 数传可发送到 Mac 的 UDP 14550，适配器填写 `udpin:0.0.0.0:14550`。共享链路按飞控系统编号填写 `target_system`。腾出串口或监听端口供适配器使用。
- 低速数传可把 `offboard_hz` 从默认 15 调到 5–10 Hz，再检查遥测和设定点是否稳定。飞控进入 Offboard 前需要持续收到设定点。在台架上验证飞控的 Offboard 丢链动作和遥控器接管。相关要求见 [PX4 Offboard 模式](https://docs.px4.io/main/en/flight_modes/offboard)。
- 卸下螺旋桨并固定机体，核对机号、心跳、位姿轴向、航向、返航点和电量。室内对齐使用任务 `fleet_transform`。室外核对任务 `geo_origin` 和 PX4 原点的高度基准，必要时填写 `wire_geo_origin`。
- 在卸桨台架确认飞手切入 POSCTL 等人工模式后，平台显示 `MANUAL` 且适配器停发设定点。人工接管会保持到飞机落地上锁。
- 台架用来核对链路和模式，起飞与刹停性能先在 SITL 验证。取消须收到新的速度遥测确认飞机停稳，超过 480 ms 时返回未确认。实机刹停时间随速度、链路频率和飞控配置变化。

## 网页虚拟摇杆

在实时时钟模式下启动后端。PX4 接入、认证并激活后，进入「单机控制」，先通过 UMP 执行「起飞」，等飞控处于 UMP 控制的 Offboard，再启用摇杆。默认 Mode 2 下，W/S 升降、A/D 转向、I/K 前后、J/L 横移。摇杆不会解锁或从地面起飞，操作完成后用单步「降落」或「返航」。

松杆及浏览器控制流中断 0.6 秒时，适配器用最近的本地位姿切换回 Offboard 位置保持。飞控心跳、位姿或航向失效时停发设定点，由 PX4 按自身丢链配置接管。飞手切到人工模式后，网页不会重新争夺控制权。
