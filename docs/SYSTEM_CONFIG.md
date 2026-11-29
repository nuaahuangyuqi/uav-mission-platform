# UMP 系统配置

用 [`ump.yaml`](../ump.yaml) 设置平台时钟、连接、存储和调度预算。用 [`launch.yaml`](../launch.yaml) 选择仿真场景、进程、服务端口和机群。编辑配置后重启后端。

生效顺序为 **代码默认值 → YAML → `UMP_*` 环境变量**。启动时只加载一份 YAML，按顺序查找显式 `load_system_config(config_path)` 参数、`UMP_CONFIG_PATH`、仓库根目录的 `ump.yaml`。显式路径不存在、YAML 语法有误或字段写错时，启动会报错。要使用纯默认值，可以指定内容为 `{}` 的 YAML。

用启动器时，`launch.yaml` 的 `backend.config_file` 默认是 `ump.yaml`，相对路径从仓库根目录解析。Shell 中已有的 `UMP_CONFIG_PATH` 优先于该字段。`backend.env` 最后写入后端进程环境。启动器还会传递所选仿真地址、前端来源以及现有的时钟和自动连接设置，开启 `sync_sim_drones` 时也会传递预设机号。用 `./scripts/launch.py --dry-run` 可查看启动器传入的值。

## 平台配置

键名都位于 `platform` 下。配置中的相对目录按后端进程工作目录解析，使用启动器时该目录为仓库根目录。

| 键 | 默认值 | 环境变量 | 作用 |
| --- | --- | --- | --- |
| `clock_mode` | `sim` | `UMP_CLOCK_MODE` | `sim` 跟随仿真逻辑时钟，`realtime` 使用平台单调时钟 |
| `log_level` | `INFO` | `UMP_LOG_LEVEL` | 调成 `DEBUG` 可查看更细的日志，`WARNING` 会减少输出 |
| `auto_connect_sim` | `true` | `UMP_AUTO_CONNECT_SIM` | 启动时先恢复保存的机群，档案为空时接入默认机群。设为 `false` 改为手动连接 |
| `sim_base_url` | `http://127.0.0.1:9200` | `UMP_SIM_BASE_URL` | 声明 `base_url` 的适配器使用的默认连接地址 |
| `sim_plugin_id` | `sim_drone_adapter` | `UMP_SIM_PLUGIN_ID` | 默认无人机适配器插件 ID |
| `default_drones` | `[uav_1, uav_2]` | `UMP_DEFAULT_DRONES` | 默认接入的机号。环境变量用逗号分隔 |
| `plugins_dir` | `null` → 仓库 `plugins/` | `UMP_PLUGINS_DIR` | 要扫描插件清单的目录 |
| `experiments_dir` | `null` → 仓库 `experiments/` | `UMP_EXPERIMENTS_DIR` | 每次任务的实验输出目录 |
| `db_path` | `null` → 实验目录下的 `platform_state.db` | `UMP_DB_PATH` | 保存机群、地图和任务摘要的 SQLite 文件。临时运行可设为 `":memory:"` |
| `maps_dir` | `null` | `UMP_MAPS_DIR` | 启动时扫描的外部 JSON／GeoJSON 地图目录 |
| `cors_origins` | `http://localhost:5173`、`http://127.0.0.1:5173` | `UMP_CORS_ORIGINS` | 允许访问后端的浏览器来源。环境变量用逗号分隔 |

## 调度与超时

真实秒按实际经过的时间计，仿真倍速不会缩短它。逻辑秒跟随平台时钟，例如在 5× 仿真中，3 个逻辑秒约等于 0.6 个真实秒。

| 键 | 默认值 | 单位 | 环境变量 | 作用及调整影响 |
| --- | --- | --- | --- | --- |
| `scheduler.plan_timeout_sec` | 15 | 真实秒 | `UMP_PLAN_TIMEOUT_SEC` | 初始规划预算。调大给求解器更多时间，调小可以更快结束卡住的初始规划 |
| `scheduler.replan_timeout_sec` | 5 | 真实秒 | `UMP_REPLAN_TIMEOUT_SEC` | 单次在线重规划预算。调大允许更复杂的修复，调小能更快处置算不完的补丁 |
| `scheduler.replan_failure_policy` | `abort` | — | `UMP_REPLAN_FAILURE_POLICY` | `abort` 中止任务并悬停。`reject` 拒绝失败的重规划或校验失败的补丁，让当前有效计划继续执行 |
| `scheduler.tick_interval_sec` | 0.2 | 逻辑秒 | — | 调度巡检间隔。调小会更频繁检查心跳和监控，也增加计算开销 |
| `scheduler.cancel_timeout_sec` | 3 | 真实秒 | `UMP_CANCEL_TIMEOUT_SEC` | 传给适配器的刹停确认时限。调小可更快判定确认失败，调大可容纳较慢的链路 |
| `scheduler.stop_wait_timeout_sec` | 6 | 真实秒 | — | 后端关停时等待任务收尾的时间。调大会延长关停等待，调小会更早取消任务协程 |
| `scheduler.planner_timeouts` | `{}` | — | — | 按清单 `plugin.yaml` 的 `id` 配置预算，值包含下面三项 |
| `scheduler.planner_timeouts.<id>.plan_timeout_sec` | `null` → 全局初始规划预算 | 真实秒 | — | 仅调整该插件的初始规划预算 |
| `scheduler.planner_timeouts.<id>.replan_timeout_sec` | `null` → 全局在线重规划预算 | 真实秒 | — | 仅调整该插件的在线重规划预算 |
| `scheduler.planner_timeouts.<id>.http_timeout_sec` | `null` → 自动解析 | 真实秒 | — | 仅调整该 HTTP 插件的客户端超时 |
| `world.heartbeat_timeout_sec` | 3 | 逻辑秒 | `UMP_HEARTBEAT_TIMEOUT_SEC` | 超过该时间未收到遥测即判离线。调大会容忍更长断流，调小会更早触发接管 |
| `world.event_debounce_sec` | 1 | 逻辑秒 | `UMP_EVENT_DEBOUNCE_SEC` | 合并短间隔的重复事件。调大会减少重复重规划，`0` 关闭防抖 |
| `plugins.http_planner_default_timeout_sec` | `null` → 插件清单的 `timeout_sec`，清单缺省为 5 | 真实秒 | — | 给 HTTP 规划器统一设置客户端超时，适用于 Schema、初始规划和重规划请求 |

任务根据规划器 ID 解析两个阶段预算。插件覆盖优先于同阶段的全局值，环境变量可修改全局值。HTTP 超时依次取插件显式覆盖、全局 HTTP 默认值或清单值。只要配置了某个插件的阶段覆盖，且没有显式指定其 HTTP 超时，客户端超时就至少等于该插件两个阶段生效预算中的较大值。

## 给复杂规划器增加预算

MILP 或 mTSP 可以用较长预算生成初始解，在线重规划仍保留较短的预算。需要在重规划失败后沿用现有计划时，将全局策略设为 `reject`。初始规划失败仍会结束任务，已发出刹停且未获确认时仍按安全流程中止。

```yaml
scheduler:
  replan_failure_policy: reject
  planner_timeouts:
    lab_milp_planner:        # 换成实际清单中的 ID
      plan_timeout_sec: 60
      replan_timeout_sec: 15
    lab_remote_rl_planner:   # 已注册的 HTTP 规划服务
      plan_timeout_sec: 45
      replan_timeout_sec: 10
      http_timeout_sec: 50
```

显式设置 HTTP 超时的例子给客户端留了 5 秒余量，调度器仍在对应阶段预算耗尽时结束等待。远端清单及其 Schema、`/plan` 和 `/replan` 契约见 [HANDOFF.md](HANDOFF.md#m11-后端配置和健康探针)。

## 核对生效配置

1. 访问 `GET /api/config`，例如 `curl http://127.0.0.1:8000/api/config`。返回的 `config_path` 是加载的文件，`config` 是合并环境变量后的值。路径字段为 `null` 时按上表解释。
2. 查看对应任务目录 `experiments/<YYYYMMDD_HHMMSS>_<run_id>/config_snapshot.json`。在 `config` 对象下查看 `planner_plugin_id`、`plan_timeout_sec`、`replan_timeout_sec`、`replan_failure_policy` 与 `cancel_timeout_sec`。这两个阶段预算已应用具体插件的覆盖。
3. 如果预算和预期不同，先看启动器预览和 `config_path`，再用任务中的规划器 ID 对照 `planner_timeouts`。`plans.jsonl` 可查看单次求解耗时和超时原因。
