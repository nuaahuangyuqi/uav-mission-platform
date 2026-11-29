import inspect
import sys
from dataclasses import dataclass
from hashlib import sha256
from importlib import import_module, invalidate_caches
from pathlib import Path
from types import ModuleType
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field

from ump.interfaces import DronePlugin, MonitorPlugin, PlannerPlugin, SkillPlugin, TaskPlugin

PluginCategory = Literal["task", "planner", "skill", "monitor", "drone"]
Plugin = TaskPlugin | PlannerPlugin | SkillPlugin | MonitorPlugin | DronePlugin
PLUGIN_TYPES: dict[PluginCategory, type[Plugin]] = {
    "task": TaskPlugin, "planner": PlannerPlugin, "skill": SkillPlugin,
    "monitor": MonitorPlugin, "drone": DronePlugin,
}


class PluginManifest(BaseModel):
    id: str = Field(min_length=1)
    name: str = ""
    version: str = ""
    category: PluginCategory
    entry_point: str = ""
    runtime: Literal["in_process"] = "in_process"
    supported_modes: list[Literal["indoor", "outdoor"]] = Field(default_factory=list)
    supported_tasks: list[str] = Field(default_factory=list)
    author: str = ""
    description: str = ""


@dataclass(frozen=True)
class PluginRegistration:
    manifest: PluginManifest
    plugin: Plugin
    config_json_schema: dict[str, Any]


class PluginRegistry:
    def __init__(self) -> None:
        self._plugins: dict[str, PluginRegistration] = {}
        self._skills: dict[str, SkillPlugin] = {}

    def register(self, manifest: PluginManifest, plugin: Plugin) -> PluginRegistration:
        if not isinstance(plugin, PLUGIN_TYPES[manifest.category]):
            raise TypeError(f"{manifest.id} 未实现 {manifest.category} 类别的插件接口")
        if manifest.id in self._plugins:
            raise ValueError(f"插件 ID 重复：{manifest.id}")

        if isinstance(plugin, SkillPlugin):
            if not getattr(plugin, "skill_name", None) or plugin.skill_name in self._skills:
                raise ValueError(f"技能名为空或重复：{manifest.id}")
            config_model = plugin.get_param_model()
        else:
            config_model = plugin.get_config_model()
        if not isinstance(config_model, type) or not issubclass(config_model, BaseModel):
            raise TypeError(f"{manifest.id} 配置模型须继承 Pydantic BaseModel")

        entry = PluginRegistration(manifest.model_copy(deep=True), plugin, config_model.model_json_schema())
        self._plugins[manifest.id] = entry
        if isinstance(plugin, SkillPlugin):
            self._skills[plugin.skill_name] = plugin
        return entry

    def scan(self, root: str | Path) -> list[PluginRegistration]:
        entries = []
        invalidate_caches()
        for path in sorted(Path(root).resolve().rglob("plugin.yaml")):
            manifest = PluginManifest.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
            module_name, sep, class_name = manifest.entry_point.partition(":")
            if not sep or not all(part.isidentifier() for part in module_name.split(".")) or not class_name.isidentifier():
                raise ValueError(f"{path} 的 entry_point 须为 module:Class")
            # 各插件共用 plugin.py 命名时，以目录构造独立包名并保留相对导入。
            package_name = f"_ump_plugin_{sha256(str(path.parent).encode()).hexdigest()}"
            if package_name not in sys.modules:
                package = ModuleType(package_name)
                package.__path__ = [str(path.parent)]
                sys.modules[package_name] = package
            module = import_module(f"{package_name}.{module_name}")
            plugin_class = getattr(module, class_name)
            if (
                not inspect.isclass(plugin_class)
                or not issubclass(plugin_class, PLUGIN_TYPES[manifest.category])
                or inspect.isabstract(plugin_class)
            ):
                raise TypeError(f"{path} 入口类须完整实现 {manifest.category} 插件接口")
            entries.append(self.register(manifest, plugin_class()))
        return entries

    def get(self, plugin_id: str) -> PluginRegistration:
        return self._plugins[plugin_id]

    def by_category(self, category: PluginCategory) -> list[PluginRegistration]:
        return [entry for entry in self._plugins.values() if entry.manifest.category == category]

    def planners_for_task(self, task_plugin_id: str, *, mode: str | None = None) -> list[PluginRegistration]:
        return [
            entry for entry in self.by_category("planner")
            if (not entry.manifest.supported_tasks or task_plugin_id in entry.manifest.supported_tasks)
            and (mode is None or not entry.manifest.supported_modes or mode in entry.manifest.supported_modes)
        ]

    def get_skill(self, skill_name: str) -> SkillPlugin | None:
        return self._skills.get(skill_name)
