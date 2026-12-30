"""E01 共享业务层。每次调用显式传入历史和客户端，避免多个用户共用对话。"""
from SmartVoyage.knowledge.modes import DEFAULT_MODE, Mode
import asyncio  # 同一批查询并发执行。
import json  # 解析模型的路由结果。
import os
import re  # 去掉模型偶尔输出的 Markdown 围栏。
import uuid  # 给每个专家任务独立编号。
from dataclasses import dataclass  # 定义统一业务返回值。
from datetime import datetime  # 计算提示词中的今天。
from zoneinfo import ZoneInfo  # 明确使用上海日期。

from langchain_openai import ChatOpenAI  # 对接兼容 OpenAI 的网关。
from python_a2a import Message, MessageRole, Task, TaskState, TextContent  # 专家通信协议。
from SmartVoyage.config import Config  # 沿用 R01 配置。
from SmartVoyage.create_logger import logger
from SmartVoyage.deployment.trace import event  # 只记录状态，不记录用户正文。
from SmartVoyage.main_prompts import SmartVoyagePrompts as P  # 复用 R07 提示词。
from SmartVoyage.utils.transport import MODEL_OPTIONS, TaskClient, service_error  # 沿用超时及错误映射。

conf = Config()  # 这里只共享配置，不保存会话。
AGENT_URLS = {  # 专家名称与地址的唯一映射。
    "WeatherQueryAssistant": os.getenv("SV_WEATHER_A2A_URL", "http://127.0.0.1:5005"),  # 天气
    "TicketQueryAssistant": os.getenv("SV_TICKET_A2A_URL", "http://127.0.0.1:5006"),  # 票务
    "TicketOrderAssistant": os.getenv("SV_ORDER_A2A_URL", "http://127.0.0.1:5007"),  # 模拟订单
}


@dataclass
class Answer:
    text: str  # 客户端可以直接展示的正文。
    agents: list[str]  # 实际分发的专家，按调用顺序记录。
    status: str = "completed"  # 另有 input_required、partial 和 failed。
    quote: dict | None = None  # 报价暂停时由 API 发布。


def create_model(factory=ChatOpenAI):
    return factory(model=conf.model_name, api_key=conf.api_key,  # 三个入口使用相同模型。
                   base_url=conf.base_url, temperature=conf.temperature, **MODEL_OPTIONS)  # 统一超时和重试。


def history(messages):
    if messages and messages[-1]["role"] == "user":  # 网页已插入当前问题，避免提示词中重复出现。
        messages = messages[:-1]  # 切片生成新列表，原会话保持不变。
    return "\n".join(f"{m['role']}: {m['content']}" for m in messages[-6:])  # 最近三轮。


def recognize_prompt(llm, previous, prompt):
    raw = (P.intent_prompt() | llm).invoke({  # 提示词先渲染，再发给意图模型。
        "current_date": datetime.now(ZoneInfo("Asia/Shanghai")).date().isoformat(),  # 解析“明天”。
        "conversation_history": previous, "query": prompt,  # 历史与当前输入分开。
    }).content.strip()  # 取出 AIMessage 正文并清理空白。
    data = json.loads(re.sub(r"^\x60{3}(?:json)?\s*|\s*\x60{3}$", "", raw, flags=re.I))  # 只解析 JSON。
    if not isinstance(data, dict):  # 拒绝数组或字符串根节点。
        raise ValueError("需要 JSON 对象")  # 交给最外层统一返回失败状态。
    intents = data.get("intents")  # 要执行的意图列表。
    queries = data.get("user_queries", {})  # 每个专家收到的具体问题。
    follow = data.get("follow_up_message", "")  # 参数不足时先追问。
    if not (isinstance(intents, list) and all(isinstance(i, str) for i in intents)  # 确认每个意图都用字符串表示。
            and isinstance(queries, dict) and isinstance(follow, str)):  # 拦截类型错误的模型输出。
        raise ValueError("意图字段类型错误")  # 防止非法数据进入任务分发。
    return list(dict.fromkeys(intents)), queries, follow.strip()  # 保序去重，避免重复订票。


def recognize(llm, previous, prompt):
    # 默认仍走 R07 提示词。无须安装重型训练依赖。
    version = os.getenv("SV_INTENT_ADAPTER", "").strip()
    if version:
        from SmartVoyage.training.routing import choose

        result = choose(version, previous, prompt)
        if result is not None:
            return result
    return recognize_prompt(llm, previous, prompt)


def make_job(index, intent, query, previous):
    text = f"{previous}\nUser: {query}".strip()  # 专家也可以读到上下文。
    message = Message(content=TextContent(text=text), role=MessageRole.USER)  # 按 A2A 用户角色封装。
    task = Task(id="task-" + str(uuid.uuid4()), message=message.to_dict())  # 一次分发对应一个任务。
    return {"index": index, "intent": intent, "agent_name": conf.intent[intent],  # 通过配置把业务意图映射为专家名。
            "query_str": query, "task": task}  # 保留原始索引，供页面定位预览区域。


def unpack(reply):
    if isinstance(reply, BaseException):  # gather 可将网络异常放回对应结果位置。
        info = service_error(reply)  # 只允许展示经过映射的错误。
        return "failed", f"{info['message']} ({info['code']})" if info else "专家请求未完成，请核对服务和任务结果。"  # 无法分类时使用通用提示。
    try:  # 兼容缺少部分字段的专家回复。
        if reply.status.state == TaskState.COMPLETED:  # 成功内容在产物中。
            text = reply.artifacts[0]["parts"][0]["text"]  # 取第一个产物中的第一段文字。
            if isinstance(text, str) and text.strip():  # 空文本不算可用的前置结果。
                return "completed", text  # 保留原文，避免再次调用模型。
            return "failed", "专家返回了空结果。"  # 不能用空回答判断订票条件。
        text = (reply.status.message or {}).get("content", {}).get("text") or "任务未完成。"  # 失败和追问读取状态。
        error = (reply.metadata or {}).get("error")  # 保留 R06 已公开的错误码。
        if error:  # 专家提供结构化错误时附上详情。
            text += "\n\n~~~json\n" + json.dumps(error, ensure_ascii=False, indent=2) + "\n~~~"  # 按 JSON 代码块展示，并保留中文。
        return ("input_required" if reply.status.state == TaskState.INPUT_REQUIRED else "failed"), text  # 区分等待用户补充和执行失败。
    except (AttributeError, TypeError, IndexError, KeyError):  # 格式异常也要阻断后续订票。
        return "failed", "专家响应格式不完整，无法确认结果。"  # 用稳定的提示代替 Python 堆栈。


async def send_batch(jobs, client_for, preview, correct=True):
    async def send(job):  # 每个任务对应一个协程。
        event("a2a.dispatched", task_id=job["task"].id)
        client = client_for(job["agent_name"])  # 由入口决定是否缓存客户端。
        if preview is None or job["intent"] == "order":  # 订单只提交一次，等待最终回执。
            return await client.send_task_async(job["task"])  # 等待 A2A 返回完整 Task。
        index = job["index"]  # 绑定本协程自己的位置。
        try:  # 只有只读查询允许预览。
            reply = await client.stream_query(job["task"], lambda text: preview(index, text))  # R08 增量通道。
        except Exception:  # 流中断可能留下半句文字。
            preview(index, "")  # 撤下不完整的预览。
            raise  # 交给 gather 隔离本次失败。
        if correct:  # SSE 由 result 统一校正，不把完整 Task 当作生成片段。
            preview(index, unpack(reply)[1])  # 用最终结果校正最后一句。
        return reply  # 向汇总层返回完整任务。
    return await asyncio.gather(*(send(job) for job in jobs), return_exceptions=True)  # 按输入顺序收集。


def chat(prompt, previous="", *, llm=None, client_for=None, preview=None, planner=None, order_last=False, correct=True,
         thread_id=None, resume=False, mode: Mode = DEFAULT_MODE, decision=None):
    agents = []  # 每轮独立记录，不能放在模块全局。
    try:  # 统一处理意图识别与编排异常。
        if llm is None:  # 网页与命令行可传入已初始化模型。
            llm = create_model()  # HTTP 请求默认按需构建模型。
        if client_for is None:  # 允许使用入口自带的客户端缓存。
            client_for = lambda name: TaskClient(AGENT_URLS[name])  # HTTP 入口不共享会话客户端。
        from SmartVoyage.workflow.graph import Nodes, run  # 延迟导入，节点复用本模块的 A2A 函数。
        nodes = Nodes(llm, client_for, preview, planner, order_last, correct)
        inputs = {"prompt":prompt, "previous":previous, "mode":mode}
        if thread_id:
            inputs["owner"] = thread_id.split(":")[0]
        state = run(nodes, inputs, thread_id, resume, decision)
        if state.get("quote") and "order" not in state["results"]:
            from SmartVoyage.orders.quotes import describe
            return Answer(describe(state["quote"]), state.get("agents", []), "input_required", state["quote"])
        return Answer(state["text"], state.get("agents", []), state["status"])
    except json.JSONDecodeError:  # 意图模型返回了非 JSON 文本。
        return Answer("意图识别 JSON 解析失败，请重试。", agents, "failed")  # 解析失败时不创建专家任务。
    except Exception as exc:  # 接住其他配置或网络异常。
        logger.error("主控异常 %s", type(exc).__name__)  # 只记录异常类型。
        if resume:
            return Answer("上次运行中断，结果待核实，请勿重复提交订单。", [], "failed")
        info = service_error(exc)  # 统一处理模型和网络异常。
        text = f"{info['message']} ({info['code']})" if info else "处理失败，请检查模型配置、意图格式和专家服务。"  # 优先保留可公开的故障原因。
        return Answer(text, agents, "failed")  # 失败时仍返回统一的数据类型。
