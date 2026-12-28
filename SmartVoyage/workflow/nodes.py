from SmartVoyage.knowledge.modes import DEFAULT_MODE
import asyncio
from langgraph.types import interrupt
from SmartVoyage.orders import quotes, service as orders
from SmartVoyage.services import chat
from SmartVoyage.utils.streaming import SentenceBuffer
from .state import State
from .trip import make_trip, parse
from SmartVoyage.knowledge.client import lookup, needs_sources, citations


class Nodes:
    def __init__(self, llm, client_for, preview=None, planner=None, order_last=False, correct=True):
        self.llm, self.client_for = llm, client_for  # 客户端和回调不写入检查点。
        self.preview, self.planner = preview, planner
        self.order_last, self.correct = order_last, correct

    def plan(self, s: State):
        prompt = s["prompt"]
        # 标准报价命令直接进入图，原始限制不能交给模型改写。
        if s.get("owner") and prompt.startswith(("模拟预订","预订","请预订","请模拟预订")):
            return dict(intents=["order"], queries={"order":prompt}, agents=[], results={})
        intents, queries, follow = (self.planner(prompt) if self.planner else
                                    chat.recognize(self.llm, s["previous"], prompt))
        if follow or "out_of_scope" in intents:
            return dict(text=follow or "我可以帮你查天气、票务或推荐景点。",
                        status="input_required" if follow else "completed")
        if "itinerary" in intents:
            data = queries.get("itinerary")
            try:
                if intents != ["itinerary"]:
                    raise ValueError
                parse(data)
            except ValueError:
                return dict(status="input_required", text="请单独提供出发地、目的地、出发日、1 至 7 天天数和单人总预算。")
            return dict(intents=intents, trip=data, agents=[], results={})
        if not intents or any(i != "attraction" and i not in chat.conf.intent for i in intents):
            return dict(text="暂不支持此意图。", status="failed")
        if any(not isinstance(queries.get(i), str) or not queries[i].strip() for i in intents):
            return dict(text="请补充具体的查询或模拟订票需求。", status="input_required")
        intents = list(dict.fromkeys(intents))  # 保序去重。
        if self.order_last:
            intents.sort(key=lambda i: i == "order")
        return dict(intents=intents, queries=queries, agents=[], results={})

    def query(self, s: State):
        jobs = [chat.make_job(n, i, s["queries"][i], s["previous"])
                for n, i in enumerate(s["intents"]) if i not in ("order", "attraction")]
        replies = asyncio.run(chat.send_batch(jobs, self.client_for, self.preview, self.correct))
        return dict(agents=[j["agent_name"] for j in jobs],
                    results={j["intent"]: chat.unpack(r) for j, r in zip(jobs, replies)})

    def collect(self, s: State):
        results = dict(s["results"])  # 复制后更新，保留原节点输出。
        facts = [f"- {i}：{text}" for i, (status, text) in results.items() if status == "completed"]
        if "order" in s["intents"] and len(facts) != len(results):
            results["order"] = ("skipped", "前置查询未完成，已跳过模拟订票。")
        return dict(context="\n".join(facts), results=results)

    def order(self, s: State):
        if s.get("owner"):
            try:
                return {"quote": quotes.issue(s["owner"],s["prompt"])}
            except ValueError as exc:
                return {"results":{**s["results"],"order":("input_required",str(exc))}}
        query = s["queries"]["order"]  # 保留用户的条件与否定词，由订单专家核对事实。
        if s["context"]:
            query += "\n已知前置信息：\n" + s["context"]
        job = chat.make_job(s["intents"].index("order"), "order", query, s["previous"])
        reply = asyncio.run(chat.send_batch([job], self.client_for, None))[0]  # 单次非流式调用。
        return dict(agents=s["agents"] + [job["agent_name"]],
                    results={**s["results"], "order": chat.unpack(reply)})

    def approve(self, s: State):
        # resume 会重进本节点，报价在上个节点已写入检查点。
        decision = interrupt(s["quote"])
        try:
            if decision.get("run_id") and decision["accept"]:
                order = orders.reserve(s["owner"],decision["run_id"],s["quote"],decision)
                text = orders.receipt(order)
            else:
                text = quotes.settle(s["quote"], s["owner"], decision)
            result = ("completed", text)
        except ValueError as exc:
            result = ("input_required", str(exc))
        return {"results":{**s["results"], "order":result}}

    def retrieve(self, s: State):
        query = s["queries"]["attraction"]
        if not needs_sources(query) and not needs_sources(s["prompt"]):
            return {"evidence": []}  # 普通推荐保留原有模型路径。
        try:
            # 在生成之前完成检索，空结果直接走追问分支。
            hits = lookup(query, mode=s.get("mode", DEFAULT_MODE))
            if hits:
                return {"evidence": hits}
            result = ("input_required", "没有找到匹配且在有效期内的资料，请补充景点或查询主题。")
        except Exception as exc:
            chat.logger.warning("知识检索失败 %s", type(exc).__name__)
            result = ("failed", "知识服务暂不可用，请检查索引与 MCP 服务。")
        return {"evidence": [], "results": {**s["results"], "attraction": result}}

    async def stream_sights(self, chain, inputs, index):
        buffer = SentenceBuffer(lambda value: self.preview(index, value))
        parts = []
        # 网络读取超时不能限制持续发送空片段的流，另限制本次生成的总时长。
        async with asyncio.timeout(chat.MODEL_OPTIONS["timeout"]):
            async for chunk in chain.astream(inputs):
                parts.append(chunk.text)
                buffer.feed(chunk.text)
        return "".join(parts).strip()

    def attraction(self, s: State):
        index = s["intents"].index("attraction")
        try:
            sources = citations(s.get("evidence", []))
            inputs = {"query": s["queries"]["attraction"]}
            if sources:
                chain = chat.P.guide_prompt() | self.llm
                inputs["evidence"] = sources
            else:
                chain = chat.P.attraction_prompt() | self.llm
            if self.preview is None:
                text = chain.invoke(inputs).content.strip()
            else:
                text = asyncio.run(self.stream_sights(chain, inputs, index))
            # 只在最终答案中追加原文，流式预览仍按句子发送。
            if sources and text:
                text = "【虚构教学资料】" + text + "\n\n**原文依据**\n\n" + sources
            result = ("completed", text) if text else ("failed", "景点推荐暂时不可用。")
        except TimeoutError:
            result = ("failed", "景点推荐生成超时，请稍后重试。")
        except Exception as exc:
            chat.logger.warning("景点推荐失败 %s", type(exc).__name__)
            result = ("failed", "景点推荐暂时不可用。")
        return dict(results={**s["results"], "attraction": result})

    def itinerary(self, s: State):
        try:
            result = make_trip(s["trip"], self.llm, s["prompt"], s["previous"],
                               mode=s.get("mode", DEFAULT_MODE))
        except Exception as exc:
            chat.logger.warning("行程查询失败 %s", type(exc).__name__)
            result = ("failed","行程资料服务异常，请检查知识 MCP 和数据库。")
        return {"results":{"itinerary":result}}

    def finish(self, s: State):
        ordered = [s["results"][i] for i in s["intents"]]  # 按用户意图顺序展示。
        states = {status for status, _ in ordered}
        status = "completed"
        if "failed" in states:
            status = "partial" if "completed" in states else "failed"
        elif "input_required" in states:
            status = "input_required"
        chat.logger.info("主控分发 %s 结果 %s", s["agents"], status)
        return dict(text="\n\n".join(text for _, text in ordered), status=status)
