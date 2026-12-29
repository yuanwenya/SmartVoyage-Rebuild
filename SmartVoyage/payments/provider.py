"""支付适配边界。业务层依赖收款回调、退款和账本查询。"""
from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class Capture:
    event_id: str
    payment_id: str
    merchant: str
    currency: str
    amount_cents: int


class Provider(Protocol):
    def verify(self, body: bytes, signature: str) -> Capture: ...
    def refund(self, payment_id: str, provider_id: str, amount_cents: int) -> str: ...
    def lookup(self, payment_id: str) -> dict | None: ...
