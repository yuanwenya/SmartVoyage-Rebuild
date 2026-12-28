import asyncio
import json
from uuid import UUID
from fastapi import APIRouter, Depends, Header, HTTPException, Response
from fastapi.responses import StreamingResponse
from time import monotonic
from SmartVoyage.api.auth import identity, bearer
from SmartVoyage.services import events, session

router = APIRouter(tags=["运行事件"])


@router.get("/runs/{rid}/events")
def subscribe(rid: UUID, last_event_id: int = Header(0, ge=0, le=2**63-1),
              uid: str = Depends(identity), credentials=Depends(bearer)):
    rid = str(rid)
    run = session.get_run(uid, rid)  # 发送响应头前验证归属，越权直接返回 404。
    first = events.after(rid, last_event_id)
    if not first and run["status"] not in ("queued", "running"):
        return Response(status_code=204)  # 已读完，或旧版本运行只有最终结果。

    async def stream():
        rows, cursor = first, last_event_id
        heartbeat = monotonic()
        while True:
            for row in rows:
                cursor = row["seq"]
                # 订阅时可能还处于 queued。报价到达时重新读取状态，终态重播才跳过旧报价。
                if row["kind"] == "quote" and (await asyncio.to_thread(session.get_run, uid, rid))["status"] != "running":
                    continue  # 已完成的运行重播时直接读取最终回执。
                data = dict(json.loads(row["payload"]), run_id=rid, seq=cursor,
                            at=row["created_at"].isoformat() + "Z")  # UTC 时间。
                payload = json.dumps(data, ensure_ascii=False)
                yield f"id: {cursor}\nevent: {row['kind']}\ndata: {payload}\n\n"  # 空行结束一帧。
                if row["kind"] == "quote":
                    return  # 等待用户期间不占用 SSE 连接。
                if row["kind"] in ("done", "failed"):
                    return  # 本轮结束。
            if monotonic() - heartbeat >= 10:
                yield ": ping\n\n"  # 注释帧不占用序号。
                heartbeat = monotonic()
            await asyncio.sleep(0.25)  # 不占用数据库连接。
            try:
                if await asyncio.to_thread(identity, credentials) != uid:
                    return
            except HTTPException:
                return  # 令牌失效后关闭连接，下一次请求由依赖返回 401。
            rows = await asyncio.to_thread(events.after, rid, cursor)  # 阻塞查询放入工作线程。

    return StreamingResponse(stream(), media_type="text/event-stream", headers={"X-Accel-Buffering": "no"})
