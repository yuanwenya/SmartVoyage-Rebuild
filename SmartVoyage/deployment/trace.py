"""生命期日志使用随机业务编号和固定事件名。"""

from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps
import re
from uuid import uuid4

from SmartVoyage.create_logger import logger

_ids = ContextVar("trace_ids", default={})
_FIELDS = ("session_id", "run_id", "task_id", "tool_request_id", "order_id", "payment_id")
_ID = re.compile(r"(?:task-)?[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", re.I)


def _valid(values):
    return {key: str(values[key]) for key in _FIELDS if values.get(key) and _ID.fullmatch(str(values[key]))}


@contextmanager
def span(**ids):
    token = _ids.set({**_ids.get(), **_valid(ids)})
    try:
        yield
    finally:
        _ids.reset(token)


def event(name, **ids):
    logger.info(name, extra={"trace": {**_ids.get(), **_valid(ids)}})


def traced_task(function):
    @wraps(function)
    def run(self, task, *args, **kwargs):
        with span(task_id=task.id):
            event("a2a.received")
            return function(self, task, *args, **kwargs)
    return run


def tool_headers():
    # 与 MCP 服务收到的 HTTP 请求共享编号。
    ids = {**_ids.get(), "tool_request_id": str(uuid4())}
    event("mcp.dispatched", **ids)
    return {"X-SV-" + key.replace("_", "-"): value for key, value in ids.items()}


def tool_received(server):
    try:
        request = server.get_context().request_context.request
    except ValueError:  # 单元测试可能直接调用工具函数。
        return
    if request is not None:
        ids = {key: request.headers.get("X-SV-" + key.replace("_", "-")) for key in _FIELDS}
        event("mcp.received", **ids)


def traced_tool(server, function):
    @wraps(function)
    def run(*args, **kwargs):
        tool_received(server)
        return function(*args, **kwargs)
    return run
