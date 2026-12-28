from SmartVoyage.knowledge.modes import DEFAULT_MODE, Mode
import json
from datetime import datetime
from zoneinfo import ZoneInfo
from .embedding import MODEL, embed
from .index import ACTIVE, milvus
from .ranking import bm25, rrf, rerank, relevance

FIELDS = ["place","source","version","section","topic","terms","text","until"]


def rank(question, mode: Mode = DEFAULT_MODE, active=ACTIVE, vector=None):
    info = json.loads(active.read_text("utf8"))
    if info["model"] != MODEL:
        raise ValueError("向量模型已变化，请重建索引")
    today = datetime.now(ZoneInfo("Asia/Shanghai")).strftime("%Y%m%d")
    # 固定同一个版本和日期，词法召回不依赖向量候选集。
    args = dict(filter=f"until >= {today}", outputFields=["id", *FIELDS])
    # 评测传入预先编码的向量，在线问答实时调用网关。
    dense = milvus("entities/search", info["name"], data=embed([question]) if vector is None else [vector], limit=20, **args)
    if mode == "vector":
        return dense
    if info["count"] > 16000:
        raise ValueError("超出本地 BM25 规模，请使用分页索引")
    # 从当前 Milvus 集合获取有效原文，避免读到尚未发布的本地文件。
    rows = milvus("entities/query", info["name"], limit=info["count"], **args)
    # 同一个 id 只保留一条，同时获得两个榜单的排名分。
    fused = rrf(dense, bm25(question, rows))
    return fused if mode == "hybrid" else rerank(question, fused)


def search(question, active=ACTIVE, *, mode: Mode = DEFAULT_MODE):
    # BM25 独立命中的片段没有 distance，统一按主题核验。
    return [{k:r[k] for k in ("source","version","section","text","until","id")}
            for r in rank(question, mode=mode, active=active) if relevance(question,r)][:3]
