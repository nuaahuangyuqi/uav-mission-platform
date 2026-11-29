import logging
import os

LOG_FORMAT = "%(asctime)s.%(msecs)03d | %(levelname)-7s | %(name)s | %(message)s"
LOG_DATE_FORMAT = "%Y-%m-%d %H:%M:%S"


def configure_logging(level: str | None = None) -> None:
    level_name = (level if level is not None else os.getenv("UMP_LOG_LEVEL", "INFO")).strip().upper()
    threshold = logging.getLevelNamesMapping().get(level_name, logging.INFO)
    root = logging.getLogger()
    handler = next((handler for handler in root.handlers if handler.name == "ump.console"), None)
    if handler is None:
        handler = logging.StreamHandler()
        handler.set_name("ump.console")
        handler.setFormatter(logging.Formatter(LOG_FORMAT, datefmt=LOG_DATE_FORMAT))
        root.addHandler(handler)
    handler.setLevel(threshold)
    # 控制台可以只显示告警，实验 runtime.log 仍可记录 INFO 和动态加载的插件日志。
    root.setLevel(min(threshold, logging.INFO))
    logging.getLogger("httpx").setLevel(logging.DEBUG if threshold == logging.DEBUG else logging.WARNING)
