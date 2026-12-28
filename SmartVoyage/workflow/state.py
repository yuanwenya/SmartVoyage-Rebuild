from SmartVoyage.knowledge.modes import Mode
from typing import TypedDict


class State(TypedDict, total=False):  # 各节点只返回本步产生的字段。
    mode: Mode  # 每轮独立保存，恢复时沿用检查点中的选择。
    owner: str  # 仅由登录后的服务端写入。
    quote: dict  # 下单前独立保存的报价快照。
    prompt: str
    previous: str  # 本轮固定的历史，恢复时不重新拼接。
    intents: list[str]  # 也是最终正文的展示顺序。
    queries: dict[str, str]
    results: dict[str, tuple[str, str]]  # 意图 → (状态, 正文)。
    agents: list[str]  # 按分发顺序记录，允许同一个票务专家出现多次。
    context: str  # 仅汇入已完成的前置查询。
    text: str
    status: str  # 早期追问、拒绝或最终汇总时才写入。
    trip: dict  # 行程参数可随检查点恢复。
    evidence: list[dict]  # E05 有效片段及版本。
