"""所有会话与运行都从登录用户出发查询，跨用户统一返回 404。"""
import json
from SmartVoyage.services.events import record
from SmartVoyage.orders import repository, service as orders
from uuid import uuid4
from fastapi import HTTPException
from SmartVoyage.services.storage import transaction


def owned(cur, uid, sid, lock=False):
    sql = "SELECT id FROM sv_sessions WHERE id=%s AND user_id=%s"  # 会话号和用户号必须同时匹配。
    cur.execute(sql + (" FOR UPDATE" if lock else ""), (sid, uid))  # 写入时锁住会话行。
    if not cur.fetchone():
        raise HTTPException(404, "会话不存在")  # 隐藏其他用户会话是否存在。


def new_session(cur, uid, title):
    sid = str(uuid4())  # 生成独立会话号。
    cur.execute("INSERT INTO sv_sessions(id,user_id,title) VALUES(%s,%s,%s)", (sid, uid, title))  # 参数与 SQL 分开传入。
    return sid


def sessions(uid):
    with transaction() as cur:
        cur.execute("SELECT id AS session_id,title,created_at FROM sv_sessions "
                    "WHERE user_id=%s ORDER BY created_at DESC", (uid,))  # 优先显示最近创建的会话。
        return cur.fetchall()


def messages(uid, sid, recent=False):
    with transaction() as cur:
        owned(cur, uid, sid)  # 先检查归属再读取正文。
        sql = ("SELECT m.run_id,m.role,m.content FROM sv_messages m "
               "JOIN sv_runs r ON r.id=m.run_id WHERE r.session_id=%s ")  # 经运行记录找到整段对话。
        # 生成提示词时跳过本轮尚未完成的输入，取最近三轮已封口的消息。
        sql += ("AND r.status NOT IN ('queued','running') ORDER BY m.id DESC LIMIT 6"
                if recent else "ORDER BY m.id")
        cur.execute(sql, (sid,))  # sid 仅作为参数。
        rows = cur.fetchall()
        return rows[::-1] if recent else rows  # 最近六条重新按时间正序排列。


def enqueue(uid, body):
    rid = str(uuid4())  # 每轮独立编号。
    with transaction() as cur:
        sid = str(body.session_id) if body.session_id else new_session(cur, uid, body.prompt[:50])  # 未指定会话时用问题前 50 个字符作标题。
        owned(cur, uid, sid, lock=True)  # 避免两个请求同时通过前置检查。
        cur.execute("SELECT id FROM sv_runs WHERE session_id=%s AND status IN ('queued','running') "
                    "LIMIT 1 FOR UPDATE", (sid,))
        if cur.fetchone():
            raise HTTPException(409, "本会话已有任务正在执行")  # 上一轮未结束时不追加新的问题。
        cur.execute("INSERT INTO sv_runs(id,session_id,status,agents) VALUES(%s,%s,'queued','[]')", (rid, sid))  # 先写父记录。
        cur.execute("INSERT INTO sv_messages(run_id,role,content) VALUES(%s,'user',%s)", (rid, body.prompt))  # 同一事务再写第一条消息。
        record(cur, rid, "status", status="queued")  # 和用户消息一起提交。
    return rid, sid  # 事务成功提交后才能返回编号。


def transition(uid, sid, rid, answer=None):
    before = "running" if answer else "queued"  # 只有排队中的运行可以开始。
    after = answer.status if answer else "running"  # 终态直接采用 E01 的 Answer.status。
    with transaction() as cur:
        owned(cur, uid, sid, lock=True)  # 后台再次验证用户和会话。
        cur.execute("UPDATE sv_runs SET status=%s,agents=%s WHERE id=%s AND session_id=%s AND status=%s",
                    (after, json.dumps(answer.agents if answer else []), rid, sid, before))
        if cur.rowcount != 1:  # 条件更新必须恰好命中一条记录。
            raise RuntimeError("运行状态已变化")  # 拒绝重复执行或覆盖终态。
        if answer:
            cur.execute("INSERT INTO sv_messages(run_id,role,content) VALUES(%s,'assistant',%s)",
                        (rid, answer.text))  # 终态和助手回答同时提交。

            record(cur, rid, "result", text=answer.text, agents=answer.agents)  # 最终正文覆盖预览。
            record(cur, rid, "failed" if after == "failed" else "done", status=after)
        else:
            record(cur, rid, "status", status=after)  # 已抢占运行。


def get_run(uid, rid):
    with transaction() as cur:
        cur.execute("SELECT r.id AS run_id,r.session_id,r.status,r.agents,COALESCE(m.content,'') AS text "
                    "FROM sv_runs r JOIN sv_sessions s ON s.id=r.session_id "
                    "LEFT JOIN sv_messages m ON r.id=m.run_id AND m.role='assistant' "  # 尚未产生助手回答时也能返回运行状态。
                    "WHERE r.id=%s AND s.user_id=%s", (rid, uid))  # 通过关联表核对所有者。
        row = cur.fetchone()
        if not row:
            raise HTTPException(404, "运行不存在")
        row["agents"] = json.loads(row["agents"])  # MySQL JSON 列恢复成列表。
        return row



def waiting(uid):
    # 按会话所有者查找尚未决策的原报价，允许重新登录后继续。
    with transaction() as cur:
        cur.execute("SELECT r.id rid,r.session_id sid,e.payload FROM sv_runs r "
                    "JOIN sv_sessions s ON s.id=r.session_id JOIN sv_events e ON e.run_id=r.id "
                    "WHERE s.user_id=%s AND r.status='running' AND e.kind='quote' "
                    "AND NOT EXISTS(SELECT 1 FROM sv_events d WHERE d.run_id=r.id AND d.kind='decision') "
                    "ORDER BY e.seq DESC", (uid,))
        return [dict(run_id=r["rid"],session_id=r["sid"],**json.loads(r["payload"])) for r in cur.fetchall()]


def claim(uid, rid, decision):
    with transaction() as cur:
        # 锁定运行，两个页面同时确认时只有一次可以写入决策事件。
        cur.execute("SELECT r.session_id,r.status FROM sv_runs r JOIN sv_sessions s ON s.id=r.session_id "
                    "WHERE r.id=%s AND s.user_id=%s FOR UPDATE",(rid,uid))
        row = cur.fetchone()
        if not row:
            raise HTTPException(404,"运行不存在")
        cur.execute("SELECT kind,payload FROM sv_events WHERE run_id=%s AND kind IN ('quote','decision') "
                    "ORDER BY seq DESC LIMIT 1 FOR UPDATE",(rid,))
        event = cur.fetchone()
        # 已经提交的同版本确认返回原订单。拒绝或旧版本继续走冲突分支。
        if event and event["kind"] == "decision" and decision["accept"]:
            previous = json.loads(event["payload"])
            if previous == decision and repository.by_run(cur,uid,rid):
                return row["session_id"], True
        if (row["status"] != "running" or not event or event["kind"] != "quote" or
                json.loads(event["payload"])["quote"]["version"] != decision["version"]):
            raise HTTPException(409,"报价已处理或版本不匹配")
        record(cur,rid,"decision",**decision)
        return row["session_id"], False


def recover():
    # 仅在单实例 API 占用端口后执行。此时旧进程已经退出。
    with transaction() as cur:
        cur.execute("SELECT r.id AS rid,r.session_id AS sid,s.user_id AS uid,r.status "
                    "FROM sv_runs r JOIN sv_sessions s ON s.id=r.session_id "
                    "WHERE r.status IN ('queued','running') FOR UPDATE")
        pending = []
        for row in cur.fetchall():
            rid = row["rid"]
            if row["status"] == "running":
                cur.execute("SELECT kind FROM sv_events WHERE run_id=%s AND kind IN ('quote','decision') "
                            "ORDER BY seq DESC LIMIT 1",(rid,))
                event = cur.fetchone()
                if event and event["kind"] == "quote":
                    continue  # 保留原报价，等待原用户决定，不自动下单。
                if not event:
                    pending.append((row["uid"], row["sid"], rid))
                    continue  # 事务结束后再恢复图，避免在锁内执行模型。
                # 如果订单事务已提交，补写回执。无需重放确认或再次扣库存。
                order = repository.by_run(cur,row["uid"],rid)
                if order:
                    text = orders.receipt(order)
                    cur.execute("INSERT INTO sv_messages(run_id,role,content) VALUES(%s,'assistant',%s)", (rid,text))
                    record(cur,rid,"result",text=text,agents=[])
                    record(cur,rid,"done",status="completed")
                    cur.execute("UPDATE sv_runs SET status='completed' WHERE id=%s", (rid,))
                    continue
                text = "确认流程中断，结果待核实，未自动重试。"
            else:
                text = "运行开始前服务中断，任务未执行。"
            cur.execute("INSERT INTO sv_messages(run_id,role,content) VALUES(%s,'assistant',%s)", (rid, text))
            record(cur, rid, "result", text=text, agents=[])
            record(cur, rid, "failed", status="failed")
            cur.execute("UPDATE sv_runs SET status='failed' WHERE id=%s", (rid,))
        return pending
