# Ubuntu 机载电脑接入 UMP

| 接入方式 | Ubuntu 端 | Mac 上的 UMP |
| --- | --- | --- |
| 开机自启和局域网发现 | 安装本目录的串口转发服务，可选安装 Wi-Fi 轮询服务 | 在「集群管理 → 无人机接入」扫描，选中设备后点「一键接入」 |
| SSH 串口直连 | 启用 SSH 登录，给登录用户串口权限 | 连接地址填 `ssh://user@192.168.1.50`。用账户密码登录时另填「SSH 登录密码」 |

两种方式都使用 Ubuntu 系统 Python，无需安装 pip 包。串口只交给一种方式使用。UMP 和 QGroundControl 可以同时连接转发服务，但台架检查时只用一端发送控制指令。

## 共用准备

1. 卸下桨叶，固定机体，用 USB 或 UART 连接 PX4。在 Ubuntu 本机执行：

   ```bash
   ls -l /dev/serial/by-id/ /dev/ttyACM* /dev/ttyTHS* /dev/ttyUSB* 2>/dev/null
   hostname -I
   ```

2. 确认飞控串口输出 MAVLink，UART 波特率和服务配置一致。USB CDC 通常无需匹配实际传输波特率。以下默认 `921600`。
3. Mac 与 Ubuntu 接入同一可信的实验局域网。将平台时钟设为实时模式，在已有平台启动配置中使用 `UMP_CLOCK_MODE=realtime`。

如要固定设备名，将下列规则保存到 `/etc/udev/rules.d/99-ump-px4.rules`，先用 `udevadm info --attribute-walk --name=/dev/ttyACM0` 查真实序列号，再替换示例值。多个同型号设备用不同序列号和链接名。

```udev
SUBSYSTEM=="tty", ATTRS{serial}=="YOUR_PX4_SERIAL", SYMLINK+="ump-px4", GROUP="dialout", MODE="0660"
```

执行 `sudo udevadm control --reload-rules` 后重新插拔，确认 `ls -l /dev/ump-px4`。

## 方案 1 · 开机自启与局域网扫描

从仓库根目录安装：

```bash
cd docs/onboard_ubuntu
sudo install -d -m 0755 /opt/ump-onboard
sudo install -d -m 0700 /etc/ump
sudo install -m 0755 wifi_roam_priority.sh px4_mavlink_onboard.py /opt/ump-onboard/
sudo install -m 0644 ump-wifi-roam.service ump-px4-mavlink.service /etc/systemd/system/
getent passwd ump-onboard >/dev/null || sudo useradd --system --no-create-home --shell /usr/sbin/nologin ump-onboard
sudo usermod -aG dialout ump-onboard
sudo systemctl daemon-reload
```

使用固定设备名或修改波特率时，执行 `sudo systemctl edit ump-px4-mavlink`，填入以下内容并按实际串口修改：

```ini
[Service]
ExecStart=
ExecStart=/usr/bin/python3 -u /opt/ump-onboard/px4_mavlink_onboard.py --device /dev/ump-px4 --baud 57600 --broadcast-port 14550
```

### 可选 · 按优先级切换 Wi-Fi

请通过 Ubuntu 本机终端或有线网络配置，切换无线网络时 SSH 会断开。无线网卡需要由 NetworkManager 管理，可用 `nmcli device status` 查看。

```bash
test -e /etc/ump/wifi_profiles.conf || sudo install -m 0600 wifi_profiles.conf.example /etc/ump/wifi_profiles.conf
sudoedit /etc/ump/wifi_profiles.conf
sudo /opt/ump-onboard/wifi_roam_priority.sh --once
sudo systemctl enable --now ump-wifi-roam
```

每行填 `SSID|PASSWORD`，首行优先级最高，密码留空表示开放网络。脚本支持常规 WPA-Personal 和开放网络。改完配置后重启 `ump-wifi-roam`。删掉的 SSID 如曾生成 `ump-roam-…` 配置，可用 `nmcli connection show` 找到后用 `sudo nmcli connection delete id '配置名'` 删除。

可用 `sudoedit /etc/ump/wifi-roam.env` 修改以下选项，再重启服务。默认使用第一块 Wi-Fi 网卡，每 10 秒检查一次，在当前连接仍有 IPv4 时保持该连接。

```ini
WIFI_IFACE=wlan0
CHECK_INTERVAL_SEC=10
PREEMPT_HIGHER_PRIORITY=0
```

将抢占开关设为 `1` 会尝试切换到更高优先级的可见网络。关闭抢占适合保留当前台架连接。

### 启动转发并在 Mac 接入

```bash
sudo systemctl enable --now ump-px4-mavlink
sudo systemctl status ump-px4-mavlink
```

若启用了 UFW，在 Ubuntu 只对实验子网开放转发。先把示例子网替换成实际实验网段：

```bash
sudo ufw allow from 192.168.1.0/24 to any port 5760 proto tcp
sudo ufw allow from 192.168.1.0/24 to any port 14550 proto udp
```

Ubuntu 向局域网发送 `14550/udp` 心跳，Mac 侧也要允许 UMP 后端接收。TCP 是原生 MAVLink，接入权限由实验网和防火墙控制。在 Mac 的「集群管理 → 无人机接入」点击「扫描局域网无人机」，核对地址与系统编号，再确认 ID 并单条或批量接入。然后到「无人机认证」核验，再到「状态与激活控制」激活。QGroundControl 如需并行看遥测，可添加 TCP 连接，端口 `5760`。

如路由器屏蔽 Wi-Fi 客户端互访或广播，检查 AP 隔离并用已知地址 `tcp:192.168.1.50:5760` 手动接入。默认广播地址为 `255.255.255.255`，可用 `--broadcast-address` 指定实际子网广播地址。设 `--broadcast-port 0` 可关闭广播。

## 方案 2 · 裸机 SSH 串口直连

1. Ubuntu 把 SSH 登录用户加入串口组，在该用户下执行以下命令后重新登录。若刚更换接入方式，先停掉串口转发服务。

   ```bash
   sudo usermod -aG dialout "$USER"
   sudo systemctl enable --now ssh
   ```

2. 确认服务器指纹，选择账号密码或公钥登录。使用公钥时，可在 Mac 上配置并检查无交互连接：

   ```bash
   ssh-copy-id user@192.168.1.50
   ssh -o BatchMode=yes user@192.168.1.50 'id; command -v python3'
   ```

3. 在「无人机接入」批量表单填一个无人机 ID，选 PX4 适配器。连接地址填 `ssh://user@192.168.1.50`，自动探测串口和 `921600 → 57600 → 115200`。知道设备和波特率时可直接填 `ssh://user@192.168.1.50:22/dev/ttyACM0?baud=921600`，固定设备名也可以用 `/dev/ump-px4`。在认证和激活页继续操作。

使用 Ubuntu 账户密码时，确认该账户允许 SSH 密码登录，然后填写「SSH 登录密码」。提交后密码框会清空，后端重启后需要重新填写才能用密码连接。使用公钥时留空，由 OpenSSH 配置或 `ssh-agent` 提供密钥。SSH 使用 `known_hosts` 保存主机指纹，登录后启动系统 Python 串口桥。

## 卸桨台架检查

- 核对机号、飞控系统编号、上锁状态和电量，再核对位置与场地坐标。已接入设备先认证，再单独激活。
- 检查遥控器人工接管、飞控失链保护和地面站急停路径。串口重新插拔后，观察服务日志并在 UMP 重新接入。
- 从 Ubuntu 本机观察 Wi-Fi 列表与网络切换，确认检查结束后仍连到预期的实验网络。按实验室流程完成台架检查后再装桨。

```bash
journalctl -u ump-wifi-roam -b -n 100 --no-pager
journalctl -u ump-px4-mavlink -b -n 100 --no-pager
nmcli -f DEVICE,TYPE,STATE,CONNECTION device status
sudo ss -ltnp 'sport = :5760'
```

若串口权限报错，执行 `id` 检查 SSH 用户的 `dialout`，服务则用 `systemctl cat ump-px4-mavlink` 检查运行用户。若只有心跳、迟迟无法接入，检查 PX4 是否在该 MAVLink 实例输出可用位姿，并核对系统编号与场地原点。

Wi-Fi 连接配置和命令参数可查阅 [NetworkManager 的 nmcli 手册](https://networkmanager.pages.freedesktop.org/NetworkManager/NetworkManager/nmcli.html)。
