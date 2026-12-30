"""Exercise real HTTP endpoints in an isolated E12 teaching deployment."""
import argparse
from pathlib import Path
import json
import secrets
from time import monotonic, sleep

import requests

ORDER = "模拟预订 航班 2026-02-04 CA1521 商务舱 1张"
KNOWLEDGE = "根据景点资料，星桥园几点开门？请给出来源。"
ITINERARY = "按历史样例规划2026年2月4日从北京到上海游览星桥园的两天单人行程，总预算3000元，不订票。"


def wait_until(poll, seconds):
    deadline = monotonic() + seconds
    while monotonic() < deadline:
        value = poll()
        if value is not None:
            return value
        sleep(1)
    raise TimeoutError("operation did not finish before the deadline")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", required=True)
    parser.add_argument("--account", type=Path, required=True, help="Private JSON file in an ignored directory")
    parser.add_argument("--check-existing", action="store_true")
    parser.add_argument("--live-model", action="store_true")
    args = parser.parse_args()

    with requests.Session() as client:
        def request(method, path, **kwargs):
            reply = client.request(method, args.url.rstrip("/") + path, timeout=20, **kwargs)
            reply.raise_for_status()
            return reply.json()

        request("GET", "/ready")
        if args.check_existing:
            saved = json.loads(args.account.read_text(encoding="utf-8"))
            account = saved["account"]
        else:
            if args.account.exists():
                raise ValueError("choose a new private account file")
            account = {"username": "e12_" + secrets.token_hex(6), "password": secrets.token_hex(20)}
            request("POST", "/auth/register", json=account)

        token = request("POST", "/auth/login", json=account)["access_token"]
        client.headers["Authorization"] = "Bearer " + token
        if args.check_existing:
            order = request("GET", "/orders/" + saved["order_id"])
            run = request("GET", "/runs/" + saved["run_id"])
            if order["status"] != "paid" or run["status"] != "completed":
                raise RuntimeError("restored order or run status differs")
            print(json.dumps({"order_id": order["id"], "status": order["status"], "run_id": run["run_id"]}))
            return

        run = request("POST", "/runs", json={"prompt": ORDER})
        rid = run["run_id"]
        quote = wait_until(lambda: next(
            (r["quote"] for r in request("POST", "/quotes/pending") if r["run_id"] == rid), None
        ), 25)
        confirmed = request("POST", f"/runs/{rid}/decision",
                            json={"version": quote["version"], "accept": True})
        oid = confirmed["order_id"]
        pay = request("POST", f"/orders/{oid}/sandbox/pay")
        if pay["status"] != "paid":
            raise RuntimeError("sandbox payment did not complete")
        args.account.parent.mkdir(parents=True, exist_ok=True)
        # This file is private and permits login after the restore. Never print the credentials.
        with args.account.open("x", encoding="utf-8") as handle:
            json.dump({"account": account, "order_id": oid, "run_id": rid}, handle)
        print(json.dumps({"run_id": rid, "order_id": oid, "payment_id": pay["id"], "status": "paid"}), flush=True)

        if args.live_model:
            pending = {name: request("POST", "/runs", json={"prompt": prompt})["run_id"]
                       for name, prompt in (("knowledge", KNOWLEDGE), ("itinerary", ITINERARY))}
            done = {}
            def poll():
                for name, run_id in pending.items():
                    if name in done:
                        continue
                    result = request("GET", f"/runs/{run_id}")
                    if result["status"] not in ("queued", "running"):
                        done[name] = result
                return done if len(done) == len(pending) else None
            for name, result in wait_until(poll, 170).items():
                print(json.dumps({"scenario": name, "run_id": result["run_id"],
                                  "status": result["status"], "text": result["text"]},
                                 ensure_ascii=False), flush=True)
                evidence = ("09:00", "star.json") if name == "knowledge" else ("第1天", "第2天", "3000")
                if (result["status"] != "completed" or result["order_id"] is not None
                        or not all(fragment in result["text"] for fragment in evidence)):
                    raise RuntimeError(f"{name} response did not contain the expected evidence")


if __name__ == "__main__":
    main()
