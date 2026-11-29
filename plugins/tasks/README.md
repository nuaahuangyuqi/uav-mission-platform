# `TaskPlugin` 开发指南（任务定义与目标评估插件）

> **权威接口定义**：`backend/src/ump/interfaces/task_plugin.py`  
> **参考标准实现**：`plugins/tasks/search_and_inspect/plugin.py`

---

## 1. 插件定位与职责边界

`TaskPlugin` 是用户高层意图进入微内核的**编译器与验收裁判**。

### 你应该在这里做什么（In-Scope）
1. **定义任务配置表单模型（`get_config_model`）**：声明用户在开始任务前需要标绘的空间几何（搜索区、走廊、巡检点、基地点）和任务参数（飞行高度、所需传感器载荷、优先级、是否持续巡逻等）。
2. **编译标准任务中间表示（`compile_mission`）**：校验任务几何有效性（如多边形面积 `> 0`、无自交），将配置转换为与具体算法无关的标准 `MissionIR`（包含一组 `SpatialTaskItem`）。
3. **评估任务目标完成度（`evaluate_goal`）**：根据当前 `WorldKB` 快照，判断业务目标是否已全部达成（例如“所有待搜区域覆盖率达标且所有已发现目标均已确认”或“搜到至少 3 个高置信度目标即提前结项”）。

### 严禁越界的红线（Out-of-Scope）
* **严禁做多机任务分配或航线规划**：不要在 `TaskPlugin` 里把区域切分给 `uav_1`/`uav_2`，也不要在这里生成弓字形航点——那是 `PlannerPlugin` 和 `SkillPlugin` 的职责。`compile_mission` 虽然接收 `drone_ids`，仅用于填入 `MissionIR.assigned_drone_ids`（或在特殊任务下校验最低编队规模）。
* **严禁处理经纬度 `WGS-84`**：哪怕用户在前端选的是“室外 Leaflet 地图”，前端也会在边界自动把点击坐标转为米制 `ENU` 再传给后端。`TaskPlugin` 收到的坐标永远已经是米制 `ENU`。
* **严禁执行任何网络 I/O、文件读写或修改全局状态**：`compile_mission` 和 `evaluate_goal` 必须是快速、确定性的纯计算函数。

---

## 2. 接口精确契约

```python
from abc import ABC, abstractmethod
from typing import Any
from pydantic import BaseModel
from ump.core.models import FrameConfig, MissionIR, WorldKB


class TaskPlugin(ABC):
    @abstractmethod
    def get_config_model(self) -> type[BaseModel]:
        """返回 Pydantic v2 配置类，用于校验输入并导出前端动态表单 JSON Schema。"""

    @abstractmethod
    def compile_mission(
        self, config: BaseModel, frame: FrameConfig, drone_ids: list[str]
    ) -> MissionIR:
        """将校验后的配置编译为 MissionIR；若几何非法（如自交或零面积多边形），直接抛出 ValueError('中文原因')。"""

    @abstractmethod
    def evaluate_goal(
        self, mission: MissionIR, kb: WorldKB
    ) -> tuple[bool, float, dict[str, Any]]:
        """
        返回 (is_achieved, progress_ratio, detail_dict)：
        - is_achieved: bool，任务核心业务目标是否已达成
        - progress_ratio: float，整体完成度 [0.0, 1.0]
        - detail_dict: 结构化进度明细（如剩余未完成 item_id、未确认 target_id）
        """
```

---

## 3. 前端地图自动标绘联动规则（零前端代码秘籍）

UMP 前端（`frontend/src/components/SchemaForm.tsx` 中的 `geometryFields`）会自动解析 `get_config_model().model_json_schema()`。当你按以下两种精确类型声明字段时，**前端会自动将其从普通输入框提升为地图顶部的交互式标绘按钮**：

| Pydantic 字段类型写法 | 前端自动识别行为 | 用户点击地图时写入的数据格式 |
| :--- | :--- | :--- |
| `list[tuple[float, float]]` | 在地图工具栏生成 **多边形绘制按钮**（按钮文字取 `Field(title=...)`） | `[[x1, y1], [x2, y2], ...]`（米制 ENU 平面顶点，不含 `z`） |
| `list[PointENU]` | 在地图工具栏生成 **离散三维点位绘制按钮**（配合界面“点位高度”输入） | `[{"x": 10.0, "y": 5.0, "z": 3.0}, ...]` |
| 其他标量/枚举/列表字段 | 在左侧「插件参数 → 任务」面板自动渲染对应表单控件 | 标准 JSON 值 |

> **最佳实践**：务必为每个 `Field` 填写清晰的中文 `title` 和 `description`（含单位与留空含义），避免前端直接显示英文变量名导致操作员误填。

---

## 4. `MissionIR` 与内核 `Validator` 静态预检衔接规范

`compile_mission()` 返回 `MissionIR` 后，内核 `Validator.validate_mission()` 会立即执行**启动前静态安全检查**。编写 `SpatialTaskItem` 时需注意以下字段约定：

1. **`kind` 空间实体类别**：可选 `"point" | "corridor" | "area" | "depot" | "dynamic_target"`。
   * `"area"`：`geometry` 至少包含 3 个 `PointENU`（通常用统一扫描高度填充 `z`），内核会检查整个多边形是否位于 `frame.geofence_polygon` 内且不与 `frame.no_fly_zones` / `kb.dynamic_nfz` 禁飞区相交。
   * `"corridor"`：`geometry` 至少 2 个 `PointENU`，内核会按折线检查是否穿出围栏或穿过禁飞区。
   * `"point"`：`geometry` 包含目标 `PointENU`，内核检查点位高度 `frame.min_alt <= z <= frame.max_alt`、围栏包含性与禁飞区互斥性。
2. **声明前置技能检查（`required_skills`）**：
   * 在 `SpatialTaskItem.metadata={"required_skills": ["PATROL_AREA"]}` 或 `MissionIR.custom_params={"required_skills": [...]}` 中声明该任务项所需的宏观或 L0 技能名；
   * 内核预检器会自动核查已选无人机是否原生支持该技能、或能否通过已注册的 `SkillPlugin` 降级为 L0 原语执行，并在前端展示 `skill_mapping`，若缺失则报 `MISSING_SKILL` 拦截。
3. **声明传感器载荷需求（`required_payloads`）**：
   * 如 `required_payloads=["camera"]` 或 `["thermal"]`。若全机群无此载荷，启动前报 `MISSING_PAYLOAD`；在规划输出侧，内核还会进一步复核执行该 `item_id` 的具体无人机是否挂载了对应载荷（`DRONE_MISSING_PAYLOAD`）。
4. **持续巡逻标志（`is_continuous`）**：
   * 普通有限任务保持默认 `is_continuous=False`：调度器在图节点执行完毕时会调用 `evaluate_goal(mission, kb)` 核验目标是否真正达成；若在运行中途提前满足 `evaluate_goal()[0] == True`，也会发布 `GOAL_ACHIEVED` 事件。
   * 若开发持续安防巡逻任务，设 `is_continuous=True`，配合支持 `loop_target_node_id` 的规划器持续循环，直至操作员点击停止或触发终止条件。

---

## 5. 完整最小可运行模板

新建目录 `plugins/tasks/corridor_patrol/`，创建以下两个文件即可被平台自动加载：

### `plugins/tasks/corridor_patrol/plugin.yaml`
```yaml
id: "corridor_patrol"
name: "走廊巡检与重点核查"
version: "1.0.0"
category: "task"
entry_point: "plugin:CorridorPatrolTask"
runtime: "in_process"
supported_modes: ["indoor", "outdoor"]
author: "Lab"
description: "标绘重点区域与关键核查点，编译为多机协同巡检任务"
```

### `plugins/tasks/corridor_patrol/plugin.py`
```python
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field
from shapely.geometry import Polygon

from ump.core.models import FrameConfig, MissionIR, PointENU, SpatialTaskItem, WorldKB
from ump.interfaces import TaskPlugin


class CorridorTaskConfig(BaseModel):
    model_config = ConfigDict(title="走廊与区域巡检配置", allow_inf_nan=False)

    patrol_polygon: list[tuple[float, float]] = Field(
        min_length=3,
        title="搜索多边形",
        description="在地图上点击至少 3 个顶点围成待搜索区域（米制 ENU）。",
    )
    cruise_altitude: float = Field(
        default=4.0, gt=0,
        title="搜索高度（米 AGL）",
        description="必须位于场地最低与最高安全高度之间。",
    )
    key_points: list[PointENU] = Field(
        default_factory=list,
        title="重点巡检点",
        description="可选。在地图上点选需要悬停详查的离散点位。",
    )
    required_payloads: list[str] = Field(
        default_factory=list,
        title="必需机载载荷",
        description="留空表示不限载荷；默认仿真机群仅挂载 camera。",
    )


class CorridorPatrolTask(TaskPlugin):
    def get_config_model(self) -> type[BaseModel]:
        return CorridorTaskConfig

    def compile_mission(
        self, config: BaseModel, frame: FrameConfig, drone_ids: list[str]
    ) -> MissionIR:
        opts = CorridorTaskConfig.model_validate(config.model_dump())
        poly = Polygon(opts.patrol_polygon)
        if not poly.is_valid or poly.area <= 0:
            raise ValueError("搜索多边形无效（存在自交或面积为零）")

        items: list[SpatialTaskItem] = [
            SpatialTaskItem(
                item_id="main_area",
                kind="area",
                geometry=[PointENU(x=x, y=y, z=opts.cruise_altitude) for x, y in opts.patrol_polygon],
                required_payloads=opts.required_payloads,
                metadata={"required_skills": ["PATROL_AREA"]},
            )
        ]
        for idx, pt in enumerate(opts.key_points, start=1):
            items.append(
                SpatialTaskItem(
                    item_id=f"key_pt_{idx}",
                    kind="point",
                    geometry=[pt],
                    priority=5,
                    required_payloads=opts.required_payloads,
                    metadata={"required_skills": ["INSPECT_POINT"]},
                )
            )

        return MissionIR(
            mission_id=uuid4().hex,
            task_plugin_id="corridor_patrol",
            frame=frame,
            items=items,
            assigned_drone_ids=list(drone_ids),
        )

    def evaluate_goal(
        self, mission: MissionIR, kb: WorldKB
    ) -> tuple[bool, float, dict[str, Any]]:
        pending_items = [it.item_id for it in mission.items if it.item_id not in kb.completed_items]
        unconfirmed_targets = [t.target_id for t in kb.targets.values() if not t.confirmed]
        total = len(mission.items) + len(kb.targets)
        done = total - len(pending_items) - len(unconfirmed_targets)
        ratio = done / total if total > 0 else 1.0
        return (not pending_items and not unconfirmed_targets), ratio, {
            "pending_items": pending_items,
            "unconfirmed_targets": unconfirmed_targets,
        }
```

---

## 6. 开发者自检清单（Checklist）

- [ ] 配置模型启用了 `ConfigDict(allow_inf_nan=False)`，且所有字段标注了中文 `title` 与 `description`；
- [ ] 多边形/折线几何在 `compile_mission` 内使用 `shapely` 校验了 `is_valid` 且面积/长度非零，非法时直接抛 `ValueError`（API 层会自动将其转为结构化预检提示 `INVALID_MISSION`）；
- [ ] 每个 `SpatialTaskItem` 的 `item_id` 在单次任务内唯一，并在 `metadata["required_skills"]` 中准确声明了所需技能名；
- [ ] `evaluate_goal()` 既考虑了静态 `mission.items` 的完成集 `kb.completed_items`，也考虑了运行期可能发现的动态目标 `kb.targets`；
- [ ] 未导入任何其他具体插件类、未调用 `time.time()`、未修改传入的 `kb` 或 `frame`。
