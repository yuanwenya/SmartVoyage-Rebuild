"""已认证的演示支付与经过签名校验的沙箱回调。"""
from uuid import UUID
from fastapi import APIRouter, Depends, Header, HTTPException, Request
from starlette.concurrency import run_in_threadpool

from SmartVoyage.api.auth import identity
from SmartVoyage.payments import service
from SmartVoyage.payments.sandbox import Sandbox

router = APIRouter(tags=["支付沙箱"])


def sandbox():
    try:
        return Sandbox()
    except RuntimeError as exc:
        raise HTTPException(503,"本机支付沙箱尚未配置") from exc


@router.post("/orders/{oid}/sandbox/pay")
def demo_pay(oid: UUID, uid: str = Depends(identity)):
    provider = sandbox()
    try:
        pay = service.start(uid,str(oid))
        if not pay:
            raise HTTPException(404,"订单不存在")
        body, signature = provider.capture(pay["id"],pay["amount_cents"])
        return service.callback(body,signature,provider)
    except ValueError as exc:
        raise HTTPException(409,str(exc)) from exc


@router.post("/payments/sandbox/webhook")
async def webhook(request: Request, x_sandbox_signature: str = Header("")):
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > 8192:
            raise HTTPException(413,"回调过大")
    try:
        return await run_in_threadpool(service.callback,bytes(body),x_sandbox_signature,sandbox())
    except ValueError as exc:
        raise HTTPException(400,str(exc)) from exc


@router.post("/orders/{oid}/refund")
def refund(oid: UUID, uid: str = Depends(identity)):
    try:
        result = service.request_refund(uid,str(oid))
    except ValueError as exc:
        raise HTTPException(409,str(exc)) from exc
    if not result:
        raise HTTPException(404,"订单不存在")
    return result
