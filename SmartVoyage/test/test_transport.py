"""离线复现慢响应、网关故障及同一 A2A 任务重放。"""
import asyncio
import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest.mock import AsyncMock, Mock, patch

import httpx
import openai
import requests
from langchain_openai import ChatOpenAI
from python_a2a import Task, TaskState

from SmartVoyage.a2a_server.order_server import TicketOrderServer
from SmartVoyage.a2a_server.ticket_server import TicketQueryServer
from SmartVoyage.utils.transport import MODEL_OPTIONS, QUERY_TIMEOUT, ORDER_TIMEOUT, TaskClient


def task(text="模拟订票"):
    return Task(id="same", message={"role": "user", "content": {"text": text}})


class TransportTests(unittest.TestCase):
    def test_no_endpoint_replay(self):
        with patch.object(TaskClient, "_fetch_agent_card", return_value=None), \
                patch("requests.post", side_effect=requests.ReadTimeout()) as post:
            client = TaskClient("http://127.0.0.1:5007")
            with self.assertRaises(requests.ReadTimeout):
                asyncio.run(client.send_task_async(task()))
            post.assert_called_once()
            self.assertTrue(post.call_args.args[0].endswith(":5007/tasks/send"))
            self.assertFalse(post.call_args.kwargs["allow_redirects"])
            self.assertEqual(post.call_args.kwargs["timeout"][1], ORDER_TIMEOUT)
            self.assertGreater(ORDER_TIMEOUT, QUERY_TIMEOUT)
            self.assertGreater(QUERY_TIMEOUT, MODEL_OPTIONS["timeout"])

    def test_duplicate_order(self):
        server = TicketOrderServer(model=Mock(), ticket_client=AsyncMock())
        started, finish = Event(), Event()

        async def process(query, error):
            started.set()
            finish.wait(4)
            return TaskState.COMPLETED, "模拟回执"

        with patch.object(server, "process", side_effect=process) as execute, \
                ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(server.handle_task, task())
            self.assertTrue(started.wait(3))
            second = pool.submit(server.handle_task, task())
            finish.set()
            self.assertEqual(first.result().artifacts, second.result().artifacts)
            self.assertEqual(server.handle_task(task()).status.state, TaskState.COMPLETED)
            conflict = server.handle_task(task("不同请求"))
            self.assertEqual(conflict.metadata["error"]["code"], "TASK_ID_CONFLICT")
            execute.assert_awaited_once()

    def test_nested_gateway_error(self):
        request = httpx.Request("POST", "https://example.invalid")
        for cause, code in [(openai.APITimeoutError(request), "MODEL_TIMEOUT"),
                            (openai.InternalServerError("private", response=httpx.Response(
                                502, request=request), body=None), "MODEL_HTTP_502")]:
            fail = ExceptionGroup("mcp", [ExceptionGroup("tools", [cause])])
            with patch("SmartVoyage.a2a_server.ticket_server.get_ticket_info", side_effect=fail):
                reply = TicketQueryServer(model=Mock()).handle_task(task())
            error = reply.metadata["error"]
            self.assertEqual(error["code"], code)
            self.assertTrue(error["retryable"])
            self.assertNotIn("private", str(reply.to_dict()))

    def test_gateway_retry_limit(self):
        for sequence in [(502, 200), (502, 502)]:
            calls = []

            def send(request):
                status = sequence[len(calls)]
                calls.append(status)
                return httpx.Response(status, json={"choices": [{"index": 0, "finish_reason": "stop",
                                        "message": {"role": "assistant", "content": "ok"}}]})

            with httpx.Client(transport=httpx.MockTransport(send)) as http:
                llm = ChatOpenAI(model="test", api_key="placeholder", base_url="https://example.invalid",
                                 http_client=http, **MODEL_OPTIONS)
                if sequence[-1] == 200:
                    self.assertEqual(llm.invoke("test").content, "ok")
                else:
                    with self.assertRaises(openai.InternalServerError):
                        llm.invoke("test")
            self.assertEqual(tuple(calls), sequence)

