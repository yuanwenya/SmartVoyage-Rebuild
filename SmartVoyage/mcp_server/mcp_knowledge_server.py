import os
from SmartVoyage.deployment.trace import tool_received
from SmartVoyage.knowledge.modes import DEFAULT_MODE, Mode
import json
from mcp.server.fastmcp import FastMCP
from SmartVoyage.knowledge.retrieve import search

server = FastMCP(name="KnowledgeTools", stateless_http=True, json_response=True,
                 host=os.getenv("SV_BIND_HOST", "127.0.0.1"), port=8004, log_level="ERROR")


# 把 Python 函数注册为可由主控调用的 MCP 工具。
@server.tool()
def search_guides(question: str, mode: Mode = DEFAULT_MODE) -> str:
    """检索自编景点资料，返回有效原文片段与来源版本。"""
    tool_received(server)
    if not question.strip() or len(question) > 2000:
        raise ValueError("问题长度不合法")
    return json.dumps(search(question, mode=mode), ensure_ascii=False)


if __name__ == "__main__":
    server.run(transport="streamable-http")
