import os
from SmartVoyage.knowledge.modes import DEFAULT_MODE, Mode
import json
import requests
from SmartVoyage.deployment.trace import tool_headers
from .ingest import DOCS


def needs_sources(question):
    # 从本地资料读取景点名，普通推荐可跳过向量检索。
    places = [json.loads(f.read_text("utf-8-sig"))["place"] for f in DOCS.glob("*.json")]
    return any(k in question for k in places + ["知识库", "规则", "开放时间", "预约", "闭园", "门票价格"])


def lookup(question, mode: Mode = DEFAULT_MODE):
    with requests.Session() as client:
        client.trust_env = False
        # 向本地无状态 MCP 服务显式调用 search_guides。
        response = client.post(os.getenv("SV_KNOWLEDGE_MCP_URL", "http://127.0.0.1:8004/mcp"), timeout=40,
            headers={"Accept":"application/json, text/event-stream", **tool_headers()},
            json={"jsonrpc":"2.0", "id":1, "method":"tools/call",
                  "params":{"name":"search_guides","arguments":{"question":question, "mode":mode}}})
        response.raise_for_status()
        result = response.json()["result"]
        if result.get("isError"):
            raise RuntimeError("知识工具执行失败")
        # 工具将命中列表编码成 JSON 文本，这里还原为列表。
        return json.loads(result["content"][0]["text"])


def citations(hits):
    # 编号与提示词中的引用对应，来源和原文由程序拼接。
    return "\n\n".join(
        f'[{n}] {h["source"]} · v{h["version"]} · 第{h["section"]}节 · 片段{h["id"]} · 有效至{h["until"]}\n'
        f'> {h["text"]}' for n, h in enumerate(hits, 1))
