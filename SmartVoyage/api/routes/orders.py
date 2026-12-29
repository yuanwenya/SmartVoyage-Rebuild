"""演示订单查询和幂等取消。"""
from uuid import UUID
from fastapi import APIRouter, Depends, HTTPException

from SmartVoyage.api.auth import identity
from SmartVoyage.orders import service

router = APIRouter(tags=["演示订单"])


@router.get("/orders")
def list_orders(uid: str = Depends(identity)):
    return service.recent(uid)


@router.get("/orders/{oid}")
def get_order(oid: UUID, uid: str = Depends(identity)):
    order = service.get(uid,str(oid))
    if not order:
        raise HTTPException(404,"订单不存在")
    return order


@router.post("/orders/{oid}/cancel")
def cancel_order(oid: UUID, uid: str = Depends(identity)):
    order = service.cancel(uid,str(oid))
    if not order:
        raise HTTPException(404,"订单不存在")
    if order["status"] == "paid":
        raise HTTPException(409,"已支付订单请发起退款")
    return order
