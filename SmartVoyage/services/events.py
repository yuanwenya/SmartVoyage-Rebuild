import json
from pathlib import Path
from SmartVoyage.services.storage import transaction


def setup():
    with transaction() as cur:
        cur.execute((Path(__file__).parents[1] / "sql/e03.sql").read_text("utf8"))  # 可重复执行。


def record(cur, rid, kind, **data):
    cur.execute("INSERT INTO sv_events(run_id,kind,payload,created_at) VALUES(%s,%s,%s,UTC_TIMESTAMP(6))",
                (rid, kind, json.dumps(data, ensure_ascii=False)))  # 沿用调用方事务。


def preview(rid, index, text):
    with transaction() as cur:  # 每次整句更新独立提交，模型继续生成时就可读取。
        record(cur, rid, "preview", index=index, text=text)  # 同一位置的快照直接替换。


def after(rid, seq):
    with transaction() as cur:
        cur.execute("SELECT seq,kind,payload,created_at FROM sv_events "
                    "WHERE run_id=%s AND seq>%s ORDER BY seq LIMIT 64", (rid, seq))
        return cur.fetchall()  # 离开事务后才能等待网络发送。


if __name__ == "__main__":
    setup()
