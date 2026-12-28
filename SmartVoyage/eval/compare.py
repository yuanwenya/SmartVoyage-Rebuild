import json
from pathlib import Path
from statistics import mean
from time import perf_counter
from SmartVoyage.knowledge.retrieve import rank, relevance, embed


def compare(k=2):
    cases = json.loads(Path(__file__).with_name("questions.json").read_text("utf8"))
    # 同一批问题只编码一次，分开报告网关与检索耗时。
    start = perf_counter()
    vectors = embed([q for q,_ in cases])
    print("batch embedding ms", round((perf_counter()-start)*1000,1))
    for mode in ("vector", "hybrid", "rerank"):
        recalls, reciprocal, times, rejected = [], [], [], []
        for (q, truth), vector in zip(cases, vectors, strict=True):
            start = perf_counter()
            rows = rank(q, mode, vector=vector)
            times.append((perf_counter()-start)*1000)
            # 用标注片段编号核对排序，评估对象是过滤前候选。
            ids = [r["id"] for r in rows]
            print(mode, q, ids[:k], round(times[-1],1))
            if truth:
                # 一道题可能有多条正确资料，逐题计算再取均值。
                recalls.append(len(set(ids[:k]) & set(truth))/len(truth))
                # 首个正确片段排名倒数，未命中记零。
                reciprocal.append(next((1/i for i,x in enumerate(ids,1) if x in truth),0))
            else:
                # 无答案样本单独统计，不能用零作召回率分母。
                rejected.append(not any(relevance(q,r) for r in rows))
        print(mode, f"Recall@{k}={mean(recalls):.3f} MRR={mean(reciprocal):.3f} "
              f"mean={mean(times):.1f}ms rejected={sum(rejected)}/{len(rejected)}",flush=True)


if __name__ == "__main__":
    compare()
