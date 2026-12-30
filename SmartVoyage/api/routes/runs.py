"""同一用户可有多个会话，每轮运行只属于一个会话。"""
from SmartVoyage.knowledge.modes import DEFAULT_MODE, Mode
from threading import BoundedSemaphore, Thread
from SmartVoyage.workflow.graph import discard
from uuid import UUID
from pydantic import BaseModel, ConfigDict, StrictBool
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Response
from SmartVoyage.api.auth import identity, limit
from SmartVoyage.api.schemas import NewSession, Run, RunRequest
from SmartVoyage.services import chat, session, events
from SmartVoyage.orders import service as orders
from SmartVoyage.services.storage import transaction
from SmartVoyage.create_logger import logger
from SmartVoyage.deployment.trace import event, span

router = APIRouter(tags=["会话与运行"])
slots = BoundedSemaphore(8)  # 保留 E01 全局并发上限，Redis 另按用户控制频率。


@router.post("/sessions", status_code=201)
def create_session(body: NewSession, uid: str = Depends(identity)):  # 身份依赖先核对 Bearer 令牌。
    limit("session:" + uid, 20)  # 限制同一用户创建会话的频率。
    with transaction() as cur:
        return {"session_id": session.new_session(cur, uid, body.title)}


@router.get("/sessions")
def list_sessions(uid: str = Depends(identity)):
    return session.sessions(uid)  # 只返回登录账号创建的会话。


@router.get("/sessions/{sid}/messages")
def list_messages(sid: UUID, uid: str = Depends(identity)):
    return session.messages(uid, str(sid))  # 路径参数先通过 UUID 校验。


def execute(uid, sid, rid, prompt, resume=False, mode: Mode = DEFAULT_MODE, decision=None):
    with span(session_id=sid, run_id=rid):
        return execute_run(uid, sid, rid, prompt, resume, mode, decision)


def execute_run(uid, sid, rid, prompt, resume, mode, decision):
    event("run.started")
    thread_id = f"{uid}:{rid}"  # 每轮独立，身份和编号来自服务器。
    try:
        if not resume:
            session.transition(uid, sid, rid)  # 恢复时已经是 running。
        try:
            previous = "" if resume else chat.history(session.messages(uid, sid, recent=True))  # 从 MySQL 取最近三轮再拼接。
            answer = chat.chat(prompt, previous, order_last=True, correct=False,
                               thread_id=thread_id, resume=resume, mode=mode, decision=decision,
                               preview=lambda i, text: events.preview(rid, i, text))  # 模型推理不持有数据库锁。
        except Exception as exc:
            logger.error("运行 %s 异常 %s", rid, type(exc).__name__)  # 不记录密码和用户问题。
            answer = chat.Answer("运行失败，请检查服务日志。", [], "failed")
        if answer.quote:
            # 持久化暂停事件后释放后台名额，保留 SQLite 检查点。
            with transaction() as cur:
                events.record(cur,rid,"quote",quote=answer.quote,text=answer.text,agents=answer.agents)
            event("run.awaiting_confirmation")
            return
        session.transition(uid, sid, rid, answer)
        event("run.finished")  # 保存最终回答和状态。
        try:
            discard(thread_id)  # 终态事务提交后才清理图状态。
        except Exception as exc:
            logger.warning("运行 %s 检查点清理失败 %s", rid, type(exc).__name__)
    finally:
        slots.release()  # 即使数据库出错也释放并发名额。


def recover_runs():
    for uid, sid, rid in session.recover():
        slots.acquire()  # 与新请求共用八个后台名额。
        try:
            Thread(target=execute, args=(uid, sid, rid, "", True)).start()
        except Exception:
            slots.release()
            raise


@router.post("/runs", response_model=Run, status_code=202)
def create_run(body: RunRequest, background: BackgroundTasks, response: Response, uid: str = Depends(identity)):
    limit("run:" + uid, 10)  # 每位用户每个 60 秒窗口最多提交 10 次。
    if not slots.acquire(blocking=False):  # 无空位则立即拒绝，不阻塞请求线程。
        raise HTTPException(429, "后台繁忙")
    try:
        rid, sid = session.enqueue(uid, body)
        event("run.queued", run_id=rid, session_id=sid)  # 写入会话、运行与用户消息。
        background.add_task(execute, uid, sid, rid, body.prompt, mode=body.mode)  # 后台只携带身份编号，不传密码或令牌。
    except Exception:
        slots.release()  # 登记失败时后台无法释放，必须在这里释放。
        raise
    response.headers["Location"] = f"/runs/{rid}"  # 允许客户端直接使用查询地址。
    return Run(run_id=rid, session_id=sid, status="queued")  # 保存 session_id 用于下一轮，run_id 用于查询本轮。


@router.get("/runs/{rid}", response_model=Run)
def get_run(rid: UUID, uid: str = Depends(identity)):
    return session.get_run(uid, str(rid))  # 即使知道编号也必须核验所有者。



class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: UUID
    accept: StrictBool


@router.post("/quotes/pending")
def pending_quotes(uid: str = Depends(identity)):
    return session.waiting(uid)


@router.post("/runs/{rid}/decision", response_model=Run)
def decide(rid: UUID, body: Decision, uid: str = Depends(identity)):
    data = body.model_dump(mode="json")  # 客户端无权提交价格、商品或用户编号。
    if not slots.acquire(blocking=False):
        raise HTTPException(429,"后台繁忙")
    try:
        sid, replay = session.claim(uid,str(rid),data)
    except Exception:
        slots.release()
        raise
    if replay:
        slots.release()
    else:
        # 运行编号取自经过认证的路径，不由请求体指定。
        execute(uid,sid,str(rid),"",resume=True,decision={**data,"run_id":str(rid)})
    result = session.get_run(uid,str(rid))
    order = orders.for_run(uid,str(rid))
    if order:
        # 即使请求在订单提交和写回会话之间重试，也能得到同一订单号。
        result["order_id"] = order["id"]
        if result["status"] == "running":
            result["text"] = orders.receipt(order)
    return result
