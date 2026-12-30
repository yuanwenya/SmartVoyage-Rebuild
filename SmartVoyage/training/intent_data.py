"""E11 固定标签、对话划分和训练输入。只读仓库自编资料。"""
from dataclasses import dataclass
import json
from pathlib import Path

DATA = Path(__file__).with_name("intent_examples.jsonl")


@dataclass(frozen=True)
class Decision:
    intents: tuple[str, ...]
    ask: bool = False


LABELS = {
    "A": Decision(("weather",)),
    "B": Decision(("weather",), True),
    "C": Decision(("flight",)),
    "D": Decision(("flight",), True),
    "E": Decision(("train",)),
    "F": Decision(("train",), True),
    "G": Decision(("concert",)),
    "H": Decision(("concert",), True),
    "I": Decision(("attraction",)),
    "J": Decision(("itinerary",)),
    "K": Decision(("itinerary",), True),
    "L": Decision(("order",)),
    "M": Decision(("order",), True),
    "N": Decision(("out_of_scope",)),
    "O": Decision(("weather", "flight")),
    "P": Decision(("weather", "train")),
}

GUIDE = (
    "旅行意图分类。只输出一个字母。A天气 B天气缺参 C机票 D机票缺参 E火车 F火车缺参 "
    "G演出票 H演出票缺参 I景点 J行程 K行程缺参 L明确订票 M订票缺参 N其他 O天气与机票 P天气与火车。"
    "只查询或明确不要订票时不要选订票，参考对话历史。"
)


def prompt(previous, question):
    return f"{GUIDE}\n历史：{previous or '无'}\n问题：{question}\n标签："


def load():
    data = {split: [] for split in ("train", "validation", "test")}
    groups, unique = {}, set()
    for line in DATA.read_text("utf-8").splitlines():
        row = json.loads(line)
        split, group = row["split"], row["dialogue_id"]
        if (
            row["label"] not in LABELS
            or groups.setdefault(group, split) != split
            or (row["previous"], row["question"]) in unique
        ):
            raise ValueError("无效标签、对话泄漏或重复样本")
        unique.add((row["previous"], row["question"]))
        data[split].append(row)
    if not all(data.values()):
        raise ValueError("三个数据划分都必须有样本")
    return data
