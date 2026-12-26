"""模型可以重试一次。A2A 只提交一次，尤其不能因超时重新提交订票。"""
from urllib.parse import urlsplit

import json
import httpx
import openai
import requests
from python_a2a import A2AClient, Task

from SmartVoyage.utils.errors import failure

# 模型客户端只重试其自身的瞬时故障，不重放整个智能体或工具。
MODEL_OPTIONS = {"timeout": 65, "max_retries": 1}
# 查询可能有四轮模型回复，订票还要等待查询子任务和两轮订票模型。
QUERY_TIMEOUT = 4 * 2 * MODEL_OPTIONS["timeout"] + 60
ORDER_TIMEOUT = QUERY_TIMEOUT + 2 * 2 * MODEL_OPTIONS["timeout"] + 30


class TaskClient(A2AClient):
    def __init__(self, url):
        # 卡片发现使用短超时，不让页面初始化也等待整个业务时限。
        super().__init__(url, timeout=4)
        self.is_order = urlsplit(url).port == 5007
        self.task_timeout = ORDER_TIMEOUT if self.is_order else QUERY_TIMEOUT

    async def stream_query(self, task, preview):
        """只用于只读查询。中断时不自动重放，只有最终 Task 能作为前置结果。"""
        if self.is_order:
            raise ValueError("订票必须走单次提交路径")
        timeout = httpx.Timeout(self.task_timeout, connect=5)
        async with httpx.AsyncClient(timeout=timeout, trust_env=False, follow_redirects=False) as client:
            async with client.stream("POST", self.endpoint_url + "/smartvoyage/query-stream",
                                     headers=self.headers, json={"params": task.to_dict()}) as response:
                response.raise_for_status()
                async for line in response.aiter_lines():
                    event = json.loads(line)
                    if event["id"] != task.id:
                        raise ValueError("流式任务 ID 不匹配")
                    if "preview" in event:
                        preview(event["preview"])
                    elif "result" in event:
                        result = Task.from_dict(event["result"])
                        if result.id != task.id:
                            raise ValueError("最终任务 ID 不匹配")
                        return result
        raise requests.ConnectionError("查询流缺少最终任务")

    def _send_task(self, task, endpoint_override=None):
        # python-a2a 0.5.10 的 send_task_async 在线程中调用本方法。
        # 固定已知 JSON-RPC 路径，禁止重定向和失败后切换到另一条路径重发。
        response = requests.post(
            self.endpoint_url + "/tasks/send",
            json={"jsonrpc": "2.0", "id": task.id, "method": "tasks/send", "params": task.to_dict()},
            headers=self.headers, timeout=(5, self.task_timeout), allow_redirects=False,
        )
        response.raise_for_status()
        if response.status_code != 200:
            raise ValueError("A2A 响应状态异常")
        body = response.json()
        if body.get("error") or not isinstance(body.get("result"), dict):
            raise ValueError("A2A 未返回任务")
        result = Task.from_dict(body["result"])
        if result.id != task.id:
            raise ValueError("A2A 任务 ID 不匹配")
        return result


def service_error(exc):
    # MCP 的异步上下文可能将模型异常包装在多层 ExceptionGroup 中。
    if isinstance(exc, BaseExceptionGroup):
        for child in exc.exceptions:
            info = service_error(child)
            if info:
                return info
    if isinstance(exc, openai.APITimeoutError):
        return failure("MODEL_TIMEOUT", "模型响应超时，请稍后再试。", "llm", retryable=True)
    if isinstance(exc, openai.APIConnectionError):
        return failure("MODEL_UNAVAILABLE", "无法连接模型网关。", "llm", retryable=True)
    if isinstance(exc, openai.APIStatusError):
        status = exc.status_code
        return failure(f"MODEL_HTTP_{status}", f"模型网关返回 HTTP {status}。", "llm",
                       retryable=status in (408, 429) or status >= 500)
    if isinstance(exc, (requests.Timeout, httpx.TimeoutException)):
        return failure("A2A_TIMEOUT", "专家响应超时，执行结果待确认，请勿重复提交。", "a2a")
    if isinstance(exc, (requests.ConnectionError, httpx.NetworkError)):
        return failure("A2A_UNAVAILABLE", "专家服务连接失败，请检查服务。", "a2a")
    return None
