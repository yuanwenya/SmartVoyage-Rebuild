import json
import logging
import os
from datetime import datetime, timezone
from pathlib import Path

# 首次导入 config 模块时会加载 .env。文件末尾创建 Config 实例时再读 config.ini。
from SmartVoyage.config import Config


class JsonLog(logging.Formatter):
    def format(self, record):
        return json.dumps(
            {"time": datetime.fromtimestamp(record.created, timezone.utc).isoformat(),
             "level": record.levelname, "event": record.getMessage(),
             **getattr(record, "trace", {})},
            ensure_ascii=False,
        )


def setup_logger(name, log_file="logs/app.log"):
    # 同一进程中，同名日志器会被复用。
    logger = logging.getLogger(name)
    if logger.handlers:
        # 已经绑定了输出渠道，直接复用。再次传入新路径也不会切换日志文件。
        return logger

    # 第一层过滤：日志器接收 DEBUG 及以上的记录，再交给各个处理器筛选。
    logger.setLevel(logging.DEBUG)
    # 停止向父日志器传递，避免父日志器再输出一次。
    logger.propagate = False

    # 例如 logs/app.log 的父目录是 logs。缺少的目录一并创建，已有目录可复用。
    # 两个输出渠道共用同一格式，依次显示日志器名称、时间、级别和正文。
    formatter = logging.Formatter("%(name)s - %(asctime)s - %(levelname)s - %(message)s")

    # 第二层过滤：终端默认写到标准错误流，只显示 INFO 及以上的记录。
    console = logging.StreamHandler()
    console.setLevel(logging.INFO)

    # 容器交给 Docker 采集 stdout/stderr，避免容器内日志文件无限增长。
    if os.getenv("SV_LOG_JSON") == "1":
        console.setFormatter(JsonLog())
        logger.addHandler(console)
        return logger

    Path(log_file).parent.mkdir(parents=True, exist_ok=True)
    # 文件默认以追加模式打开，保留 DEBUG 细节，方便事后排查。
    file = logging.FileHandler(log_file, encoding="utf-8")
    file.setLevel(logging.DEBUG)

    # 给两个处理器分别设置格式，再把它们挂到同一个日志器上。
    for handler in (console, file):
        handler.setFormatter(formatter)
        logger.addHandler(handler)
    return logger


# 首次导入本模块时，先从 Config 取日志路径，再创建其他模块可以直接导入的 logger。
logger = setup_logger("SmartVoyage", Config().log_file)
