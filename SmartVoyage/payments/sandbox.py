"""本机支付沙箱。签名、收款和退款使用独立的模拟供应商账本。"""
import hashlib
import hmac
import json
import os
from uuid import UUID, uuid4

from SmartVoyage.services.storage import transaction
from .provider import Capture

MERCHANT = "smartvoyage-sandbox"


class Sandbox:
    def __init__(self):
        key = os.getenv("SV_SANDBOX_SECRET", "").encode()
        if len(key) < 32:
            raise RuntimeError("SV_SANDBOX_SECRET 至少需要 32 字节")
        self.key = key

    def signature(self, body):
        return hmac.new(self.key, body, hashlib.sha256).hexdigest()

    def verify(self, body, signature):
        # 对原始请求体验签，再解码 JSON。字段整理会改变参与签名的字节。
        if not hmac.compare_digest(self.signature(body).encode("ascii"), signature.encode("utf-8")):
            raise ValueError("回调签名无效")
        try:
            event = Capture(**json.loads(body))
            if (str(UUID(event.event_id)) != event.event_id
                    or str(UUID(event.payment_id)) != event.payment_id
                    or type(event.amount_cents) is not int or event.amount_cents <= 0
                    or not isinstance(event.merchant,str) or not isinstance(event.currency,str)):
                raise ValueError
        except (ValueError, TypeError, AttributeError) as exc:
            raise ValueError("回调格式无效") from exc
        return event

    def capture(self, payment_id, amount_cents):
        # 供应商流水先提交，随后回调可以丢失或重复送达。
        with transaction() as cur:
            cur.execute("INSERT INTO sv_sandbox_ledger(payment_id,provider_id,amount_cents,merchant) "
                        "VALUES(%s,%s,%s,%s) ON DUPLICATE KEY UPDATE payment_id=sv_sandbox_ledger.payment_id",
                        (payment_id,str(uuid4()),amount_cents,MERCHANT))
            cur.execute("SELECT * FROM sv_sandbox_ledger WHERE payment_id=%s", (payment_id,))
            row = cur.fetchone()
        body = json.dumps(dict(event_id=row["provider_id"],payment_id=payment_id,
                               merchant=row["merchant"],currency="CNY",
                               amount_cents=row["amount_cents"]), separators=(",",":")).encode()
        return body,self.signature(body)

    def refund(self, payment_id, provider_id, amount_cents):
        with transaction() as cur:
            cur.execute("SELECT * FROM sv_sandbox_ledger WHERE payment_id=%s FOR UPDATE",(payment_id,))
            row = cur.fetchone()
            if not row or row["provider_id"] != provider_id or row["amount_cents"] != amount_cents:
                raise ValueError("沙箱流水不匹配")
            if row["refund_id"]:
                return row["refund_id"]  # 同一流水退款重试返回原退款号。
            ref = str(uuid4())
            cur.execute("UPDATE sv_sandbox_ledger SET refund_id=%s WHERE payment_id=%s",(ref,payment_id))
            return ref

    def lookup(self, payment_id):
        with transaction() as cur:
            cur.execute("SELECT * FROM sv_sandbox_ledger WHERE payment_id=%s",(payment_id,))
            return cur.fetchone()
