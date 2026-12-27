import json
import re
from datetime import date
from pathlib import Path

DOCS = Path(__file__).with_name("docs")


def chunks(folder=DOCS, size=200):
    if size < 1:
        raise ValueError("切片长度必须为正数")
    rows = []
    # 排序保证相同资料每次生成相同片段编号。
    for file in sorted(folder.glob("*.json")):
        doc = json.loads(file.read_text("utf-8-sig"))
        for n, part in enumerate(doc["sections"], 1):
            text = " ".join(part["text"].split())  # 清理多余空白。
            if not text or not part["terms"] or not all(part["terms"]):
                raise ValueError(file.name)
            # 日期转成整数，供 Milvus 在向量检索时过滤。
            until = int(date.fromisoformat(part["until"]).strftime("%Y%m%d"))
            while text:
                # 优先在窗口内最后一个句末切开，超长单句才硬切。
                ends = [m.end() for m in re.finditer("[。！？]", text[:size])]
                cut = len(text) if len(text) <= size else (ends[-1] if ends else size)
                # 每条向量都携带原文位置，避免回答时再猜来源。
                rows.append(dict(id=len(rows)+1, place=doc["place"], version=doc["version"],
                                 source=file.name, section=n, topic=part["topic"],
                                 terms=part["terms"], until=until, text=text[:cut]))
                text = text[cut:].strip()
    if not rows:
        raise ValueError("没有可索引的片段")
    return rows
