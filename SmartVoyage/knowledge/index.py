import os
import hashlib
import json
from uuid import uuid4
import requests
from .embedding import embed, MODEL, DIM
from .ingest import chunks, DOCS

ACTIVE = DOCS.parents[1] / "runtime" / "knowledge.json"


def milvus(action, name, **params):
    with requests.Session() as client:
        client.trust_env = False
        r = client.post(os.getenv("SV_MILVUS_URL", "http://127.0.0.1:19530").rstrip("/") + "/v2/vectordb/" + action,
                        json=dict(collectionName=name, **params), timeout=30)
        r.raise_for_status()
        body = r.json()
        # HTTP 成功后仍要检查 Milvus 业务状态。
        if body["code"] != 0:
            raise RuntimeError(str(body.get("message", "Milvus error"))[:180])
        return body.get("data")


def build(folder=DOCS, active=ACTIVE):
    rows = chunks(folder)
    # 模型、维度或任一片段变化都要重新建库。
    digest = hashlib.sha256(json.dumps([MODEL, DIM, rows], sort_keys=True).encode()).hexdigest()
    if active.exists():
        old = json.loads(active.read_text("utf8"))
        # 同时核对数据库中的集合，避免数据卷删除后误判为已建库。
        if old["digest"] == digest and milvus("collections/has", old["name"])["has"]:
            return old
    name = "sv_" + uuid4().hex  # 新集合构建完成后再切换。
    # 编码时加入景点名和主题，展示引用时仍使用原文。
    vectors = embed([f'{r["place"]} {r["topic"]} {r["text"]}' for r in rows])
    milvus("collections/create", name, dimension=DIM, metricType="COSINE", autoId=False,
           params={"consistencyLevel":"Strong"})
    for i in range(0, len(rows), 32):
        # 按相同下标组合元数据和向量，严格检查两侧长度。
        batch = [dict(r, vector=v) for r, v in zip(rows[i:i+32], vectors[i:i+32], strict=True)]
        result = milvus("entities/insert", name, data=batch)
        if result["insertCount"] != len(batch):
            raise RuntimeError("写入不完整")
    info = dict(name=name, model=MODEL, digest=digest, count=len(rows))
    active.parent.mkdir(exist_ok=True, parents=True)
    tmp = active.with_suffix("." + name)
    tmp.write_text(json.dumps(info), encoding="utf8")
    # 全部写入成功后原子替换本机索引指针，旧集合继续保留。
    tmp.replace(active)
    return info


if __name__ == "__main__":
    print(build())
