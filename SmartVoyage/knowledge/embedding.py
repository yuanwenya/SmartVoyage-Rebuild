import os
import math
import requests
from SmartVoyage.config import Config

conf = Config()
MODEL = os.getenv("EMBEDDING_MODEL", "bge-m3")
DIM = 1024


def embed(texts):
    vectors = []
    with requests.Session() as client:
        client.trust_env = False
        # 文档和查询共用同一模型，每批最多发送 32 条。
        for i in range(0, len(texts), 32):
            batch = texts[i:i+32]
            r = client.post(conf.base_url.rstrip("/") + "/embeddings",
                            headers={"Authorization": "Bearer " + conf.api_key},
                            json={"model": MODEL, "input": batch}, timeout=30, allow_redirects=False)
            r.raise_for_status()
            # 按返回的批内序号还原输入顺序，防止向量与原文错位。
            items = sorted(r.json()["data"], key=lambda x: x["index"])
            if [x["index"] for x in items] != list(range(len(batch))):
                raise ValueError("向量批次不完整")
            for item in items:
                v = item["embedding"]
                # 拒绝维度错误、非有限数或全零向量。
                if len(v) != DIM or not all(map(math.isfinite, v)) or not any(v):
                    raise ValueError("向量维度或数值异常")
                vectors.append(v)
    return vectors
