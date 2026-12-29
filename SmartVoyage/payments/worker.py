"""独立退款 worker 与只读对账入口。"""
import argparse
import json
from time import sleep

from SmartVoyage.create_logger import logger
from SmartVoyage.orders.repository import setup
from .sandbox import Sandbox
from .service import reconcile, refund_once


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("mode",choices=["refund","reconcile"])
    args = cli.parse_args()
    setup()
    provider = Sandbox()
    if args.mode == "reconcile":
        print(json.dumps(list(reconcile(provider)),ensure_ascii=False))
        return
    while True:
        try:
            if refund_once(provider):
                continue
        except Exception as exc:
            logger.warning("退款任务稍后重试 %s",type(exc).__name__)
        sleep(1)


if __name__ == "__main__":
    main()
