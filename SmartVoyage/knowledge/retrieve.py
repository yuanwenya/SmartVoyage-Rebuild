import json
from datetime import datetime
from zoneinfo import ZoneInfo
from .embedding import MODEL, embed
from .index import ACTIVE, milvus


def search(question, active=ACTIVE):
    info = json.loads(active.read_text("utf8"))
    if info["model"] != MODEL:
        raise ValueError("向量模型已变化，请重建索引")
    today = datetime.now(ZoneInfo("Asia/Shanghai")).strftime("%Y%m%d")
    # 先排除已失效的片段，再按 COSINE 相似度取前 20 条。
    hits = milvus("entities/search", info["name"], data=embed([question]),
                  filter=f"until >= {today}", limit=20,
                  outputFields=["place","source","version","section","topic","terms","text","until"])
    result = []
    for hit in hits:
        if hit["place"] not in question or not any(k in question for k in hit["terms"]):
            continue  # 同名景点也要匹配主题，防止拿开放时间回答票价。
        # COSINE 越大越相似，0.45 是本例的初始阈值。
        if float(hit["distance"]) < 0.45:
            continue
        result.append({k:hit[k] for k in ("source","version","section","text","until","id")})
    # 限制送入生成模型的片段数量。
    return result[:3]
