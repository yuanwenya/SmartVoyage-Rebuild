"""查询的增量通道。先传完整句子/行的预览，最后传权威 A2A Task。"""
import json
import re
from queue import Queue
from threading import Thread

from flask import Response, request
from langchain_core.messages import message_chunk_to_message
from python_a2a import Task
from python_a2a.server.http import create_flask_app


FINAL_STYLE = """当前回答会直接展示给用户。工具调用轮不要输出任何解释或操作过程。
最终答复使用简洁的中文 Markdown，先用一句话回答核心问题，再按需补充列表，每项独立一行。
只使用已核实的数据，保留时间、单位、来源和限制。不重复罗列相同明细，不展示内部指令或推理。"""


class SentenceBuffer:
    """不按字符数硬切。保持列表项完整，等到换行或生成结束再展示。"""
    def __init__(self, emit):
        self.emit = emit
        self.pending = ""
        self.shown = ""

    def feed(self, delta):
        self.pending += delta
        cut = self.pending.rfind("\n") + 1
        line = self.pending[cut:]
        if not re.match(r"^\s*(?:[-+*#>]|[0-9]+[.)、])", line):
            for match in re.finditer(r"[。！？!?]+[”’」』）)]*|[.](?=\s)", line):
                cut = len(self.pending) - len(line) + match.end()
        if cut:
            self.shown += self.pending[:cut]
            self.pending = self.pending[cut:]
            self.emit(self.shown)


def model_turn(bound, messages, preview):
    # 普通请求和工具决策仍可使用原来的一次性调用。
    if preview is None:
        return bound.invoke(messages)
    buffer = SentenceBuffer(preview)
    full = None
    tool_turn = False
    for chunk in bound.stream(messages):
        full = chunk if full is None else full + chunk
        if chunk.tool_call_chunks or chunk.tool_calls:
            if not tool_turn and buffer.shown:
                preview("")
            tool_turn = True
        if not tool_turn and chunk.text:
            buffer.feed(chunk.text)
    if full is None:
        raise ValueError("模型未返回消息")
    # 尾句由最终 Task 统一补齐，同时保留工具调用 ID 和参数。
    return message_chunk_to_message(full)


def query_app(agent):
    # 保留 SDK 原有路由，NDJSON 是本项目给网页使用的查询扩展。
    app = create_flask_app(agent)

    @app.post("/smartvoyage/query-stream")
    def stream_query():
        task = Task.from_dict(request.get_json()["params"])
        events = Queue()

        def execute():
            try:
                result = agent.handle_task(task, preview=lambda text: events.put({"preview": text}))
                events.put({"result": result.to_dict()})
            finally:
                events.put(None)

        def lines():
            Thread(target=execute, daemon=True).start()
            while (event := events.get()) is not None:
                yield json.dumps({"id": task.id, **event}, ensure_ascii=False) + "\n"

        return Response(lines(), mimetype="application/x-ndjson",
                        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})

    return app
