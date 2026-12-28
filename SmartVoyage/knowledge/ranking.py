"""小型中文资料库的词法召回、排名融合与可解释重排。"""
import math
import re
from collections import Counter


def tokens(text):
    # 汉字相邻二元组保留词序，数字和英文按连续串处理。
    return [
        term for word in re.findall(r"[一-鿿]+|[a-z0-9]+", text.lower())
        for term in ([word] if word.isascii() or len(word)==1 else
                     [word[i:i+2] for i in range(len(word)-1)])]


def bm25(question, rows):
    # 每个片段单独计词频，文档长度使用分词后的词数。
    docs = [Counter(tokens(r["place"]+r["topic"]+r["text"])) for r in rows]
    # df 只统计出现过该词的文档数。
    df = Counter(t for doc in docs for t in doc)
    n = len(docs)
    # 空库或全空文档也要避免除零。
    avg = sum(d.total() for d in docs) / max(n, 1) or 1
    # 同一个查询词只计算一次。
    terms = set(tokens(question))

    def score(doc):
        # k1=1.5 控制词频饱和，b=0.75 控制长度归一化。
        norm = 1.5 * (0.25 + 0.75 * doc.total() / avg)
        return sum(math.log1p((n-df[t]+0.5)/(df[t]+0.5)) * doc[t]*2.5/(doc[t]+norm)
                   for t in sorted(terms.intersection(doc)))

    # 先按相关性降序，再按片段编号稳定打破平局。
    pairs = [(score(d), r) for d, r in zip(docs, rows, strict=True)]
    return [r for value, r in sorted(pairs, key=lambda x:(-x[0], x[1]["id"])) if value > 0][:20]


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
