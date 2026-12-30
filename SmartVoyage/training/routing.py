"""可选 LoRA 路由。历史、订票和规划仍由原提示词处理。"""
from functools import lru_cache
from pathlib import Path
from threading import Lock
import re

from SmartVoyage.create_logger import logger

READ_ONLY = {"weather", "flight", "train", "concert", "attraction"}
ORDER_WORDS = re.compile(r"订|下单|买|抢票|购票|付款|支付")
RELATIVE_DATE = re.compile(r"今天|明天|后天|周[一二三四五六日末天]|昨天|本周|下周|下月|月底")
INFERENCE = Lock()


@lru_cache(maxsize=1)
def adapter(version):
    from .model import IntentAdapter

    folder = Path(__file__).resolve().parents[1] / "runtime" / "intent" / version
    return IntentAdapter(folder)


def choose(version, previous, question):
    # 应用只加载受控运行目录中的版本，不接受请求体传来的模型路径。
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,40}", version):
        return None
    if (
        previous
        or len(question) > 300
        or ORDER_WORDS.search(question)
        or RELATIVE_DATE.search(question)
    ):
        return None
    try:
        # GPU 推理串行化，避免并发请求同时占用大量显存。
        with INFERENCE:
            decision, confidence = adapter(version).predict(previous, question)
    except Exception as exc:
        logger.warning("意图适配器回退 %s", type(exc).__name__)
        return None

    # 低置信度、需追问或多意图需要原提示词处理参数及查询改写。
    if confidence < 0.8 or decision.ask or len(decision.intents) != 1:
        return None
    intent = decision.intents[0]
    if intent not in READ_ONLY:
        return None
    # 已有只读专家接收原查询。模型这里从未获得发单权限。
    return [intent], {intent: question}, ""
