"""模拟 MySQL 错误，验证 MCP 消息和两个 A2A 任务的错误字段。"""
import json
import unittest
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, Mock, patch

import mysql.connector
from langchain_core.messages import AIMessage
from mcp.shared.memory import create_connected_server_and_client_session
from python_a2a import Task, TaskState

from SmartVoyage.a2a_server import order_server as order, ticket_server as ticket
from SmartVoyage.mcp_server.mcp_ticket_server import create_ticket_mcp_server, query_tickets
from SmartVoyage.mcp_server.mcp_weather_server import WeatherService
from SmartVoyage.utils.errors import database_error


def task():
    return Task(id="test", message={"role": "user", "content": {"text": "模拟订 CA1521 两张"}})


class ErrorTests(unittest.TestCase):
    def test_database_codes(self):
        for errno, code, retry in [(2003, "DATABASE_UNAVAILABLE", True),
                                   (1045, "DATABASE_AUTH_FAILED", False),
                                   (1146, "DATABASE_SCHEMA_ERROR", False),
                                   (1064, "DATABASE_QUERY_FAILED", False)]:
            exc = mysql.connector.Error(msg="sensitive-data", errno=errno)
            with patch("mysql.connector.connect", side_effect=exc):
                for result in [query_tickets("SELECT * FROM flight_tickets WHERE flight_number='CA1521'"),
                               WeatherService()._read("SELECT 1", ())]:
                    error = json.loads(result)
                    self.assertEqual((error["code"], error["retryable"]), (code, retry))
                    self.assertEqual(error["errno"], errno)
                    self.assertFalse(error["correctable"])
                    self.assertNotIn("sensitive-data", result)

    def test_mcp_to_parent(self):
        @asynccontextmanager
        async def session(*args, **kwargs):
            async with create_connected_server_and_client_session(create_ticket_mcp_server()) as client:
                yield client, None, None

        @asynccontextmanager
        async def session_context(client):
            # 内存会话在外层已初始化。
            wrapped = Mock(wraps=client)
            wrapped.initialize = AsyncMock()
            yield wrapped

        model = Mock()
        invoke = model.bind_tools.return_value.invoke
        invoke.return_value = AIMessage(content="", tool_calls=[dict(
            id="query_1", name="query_tickets", type="tool_call",
            args={"sql": "SELECT * FROM flight_tickets WHERE flight_number='CA1521'"})])
        exc = mysql.connector.Error(msg="sensitive-data", errno=2003)
        # 只替换传输方式和数据库连接；实际执行 MCP 工具及查询智能体。
        with patch("mysql.connector.connect", side_effect=exc), patch.object(
                ticket, "streamablehttp_client", session), patch.object(ticket, "ClientSession", lambda client, _: session_context(client)):
            child = ticket.TicketQueryServer(model).handle_task(task())
        invoke.assert_called_once()
        self.assertEqual(child.metadata["error"], database_error(2003))
        client = AsyncMock()
        client.send_task_async.return_value = Task.from_dict(child.to_dict())
        with patch.object(order, "order_tickets") as submit:
            parent = order.TicketOrderServer(model, client).handle_task(task())
            submit.assert_not_awaited()
        self.assertEqual(parent.status.state, TaskState.FAILED)
        self.assertEqual(parent.metadata["error"], child.metadata["error"])
        self.assertEqual(parent.status.message["content"]["text"], database_error(2003)["message"])
        self.assertFalse(parent.artifacts)

    def test_bad_query(self):
        error = json.loads(query_tickets("not a query"))
        self.assertEqual(error["code"], "INVALID_QUERY_PARAMETER")
        self.assertTrue(error["correctable"])

    def test_no_data(self):
        with patch("SmartVoyage.mcp_server.mcp_ticket_server.service.execute_query",
                   return_value='{"status":"no_data","message":"无记录"}'):
            payload = json.loads(query_tickets("SELECT * FROM flight_tickets WHERE flight_number='CA1521'"))
        self.assertEqual(payload["status"], "no_data")
        self.assertNotIn("code", payload)
