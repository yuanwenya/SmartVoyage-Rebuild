"""单实例 HTTP 服务。"""
import os
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
import mysql.connector
from redis.exceptions import RedisError
from SmartVoyage.api import auth
from SmartVoyage.api.routes.events import router as events_router
from SmartVoyage.api.routes.runs import router, recover_runs
from SmartVoyage.services.storage import cache, transaction
from SmartVoyage.orders.repository import setup as setup_orders
from SmartVoyage.api.routes.orders import router as orders_router
from SmartVoyage.api.routes.payments import router as payments_router

app = FastAPI(title="SmartVoyage", version="0.2.0")
app.include_router(events_router)  # E03 事件订阅。
app.include_router(auth.router)  # 注册身份接口。
app.include_router(router)  # 注册会话与运行接口。
app.include_router(orders_router)
app.include_router(payments_router)


@app.middleware("http")
async def no_store(request: Request, call_next):
    response = await call_next(request)  # 先让对应路由生成响应。
    response.headers["Cache-Control"] = "no-store"  # 避免中间缓存保留令牌和用户对话。
    return response


@app.exception_handler(RequestValidationError)
async def invalid(request, exc):
    errors = [{"loc": e["loc"], "type": e["type"]} for e in exc.errors()]  # 不回显包含密码的原始请求。
    return JSONResponse({"detail": errors}, status_code=422)  # 仍保留校验失败的字段位置。


@app.exception_handler(RedisError)
@app.exception_handler(mysql.connector.Error)
async def unavailable(request, exc):
    return JSONResponse({"detail": "数据服务暂不可用"}, status_code=503)  # Redis 故障时禁止绕过登录。


@app.get("/health")
def health():
    cache.ping()  # 令牌存储不可达时拒绝报告就绪。
    return {"status": "ok", "service": "SmartVoyage"}


@app.get("/ready")
def ready():
    """验证当前应用账号可读取业务迁移表。外部模型按需调用。"""
    health()
    with transaction() as cursor:
        for table in ("sv_runs", "sv_events", "sv_orders", "sv_payments"):
            cursor.execute(f"SELECT 1 FROM {table} LIMIT 1")
            cursor.fetchall()
    return {"status": "ready", "service": "SmartVoyage"}


if __name__ == "__main__":
    import uvicorn
    import socket
    with socket.socket() as sock:
        sock.bind((os.getenv("SV_BIND_HOST", "127.0.0.1"), 8010))  # 先占用端口，避免重复启动时误判现有任务已中断。
        setup_orders()  # 表迁移先于恢复中的订单查询。
        recover_runs()  # 单实例仅恢复安全节点，不重发订单。
        uvicorn.Server(uvicorn.Config(app, workers=1)).run(sockets=[sock])  # 使用已经绑定的套接字。
