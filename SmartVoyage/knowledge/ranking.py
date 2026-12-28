"""中文分词、词法召回、排名融合与主题重排。"""
import re
from collections import Counter
import jieba
from rank_bm25 import BM25Plus


def tokens(text):
    # 搜索模式同时保留长词与可检索的短词，去除空白和标点。
    return [w for w in jieba.cut_for_search(text.lower()) if re.search(r"\w", w)]


def bm25(question, rows):
    docs = [tokens(f'{r["place"]} {r["topic"]} {r["text"]}') for r in rows]
    terms = tokens(question)
    if not any(docs) or not terms:
        return []
    # BM25+ 的 delta 会让零命中也有基础分，显式排除没有交集的片段。
    scores = BM25Plus(docs, k1=1.5, b=0.75).get_scores(terms)
    matched = [i for i, doc in enumerate(docs) if set(terms).intersection(doc)]
    order = sorted(matched, key=lambda i: (-scores[i], rows[i]["id"]))
    return [rows[i] for i in order[:20]]


def rrf(*lists):
    # 同一片段可以在两路各得一次分，按主键合并。
    scores, items = Counter(), {}
    for rows in lists:
        for rank, row in enumerate(rows, 1):
            key = row["id"]
            # 从 1 开始计名次，不直接相加不同量纲的原始分。
            scores[key] += 1 / (60 + rank)
            items[key] = row
    return [items[k] for k in sorted(items, key=lambda k:(-scores[k], k))]


EXTRA = {"开放时间": ("何时能进去", "开园", "停止入园", "周一"),
         "预约": ("二维码", "凭证"), "步行攻略": ("南门", "北门", "观星台", "木桥", "行程")}


def relevance(q, row):
    # 不把普通开放时间套在夜间活动上。
    if row["place"] not in q or (any(x in q for x in ("夜游","夜场","灯会")) and row["topic"] != "夜游"):
        return 0
    # 使用章节原有关键词和当前领域的补充表达。
    words = set(row["terms"]) | set(EXTRA.get(row["topic"], ()))
    return sum(len(w) for w in words if w in q)


def rerank(q, rows):
    # 主题证据越强越靠前，分数相同时稳定保留融合顺序。
    return sorted(rows, key=lambda r: relevance(q,r), reverse=True)
