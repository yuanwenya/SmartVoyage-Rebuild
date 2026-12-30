import os
import json
import httpx

BASE = os.getenv("SV_API_URL", "http://127.0.0.1:8010")


def request(path, token="", **body):
    headers = {"Authorization": "Bearer " + token} if token else {}
    with httpx.Client(base_url=BASE, headers=headers, trust_env=False, timeout=15) as client:
        response = client.post(path, json=body)  # 创建运行只发一次。
        response.raise_for_status()
        return response.json() if response.content else {}


def get(path, token):
    with httpx.Client(base_url=BASE, headers={"Authorization":"Bearer "+token},
                      trust_env=False,timeout=15) as client:
        response = client.get(path)
        response.raise_for_status()
        return response.json()


def follow(token, run, preview, status):
    rid = run["run_id"]
    path = f"/runs/{rid}"
    with httpx.Client(base_url=BASE, headers={"Authorization": "Bearer " + token},
                      trust_env=False, timeout=20) as client:
        for attempt in range(3):  # 只重试订阅。
            try:
                headers = {"Last-Event-ID": str(run.get("cursor", 0))}
                with client.stream("GET", path + "/events", headers=headers) as response:
                    response.raise_for_status()
                    if response.status_code == 204:
                        break
                    for line in response.iter_lines():  # 服务端每帧的 data 是单行 JSON。
                        if line.startswith("event: "):
                            kind = line[7:]
                        elif line.startswith("data: "):
                            data = json.loads(line[6:])
                            if data["run_id"] != rid or data["seq"] <= run.get("cursor", 0):
                                continue  # 忽略其他运行和已经显示的序号。
                            if kind == "status":
                                status.caption("正在排队…" if data["status"] == "queued" else "正在处理…")
                            elif kind == "preview":
                                preview(data["index"], data["text"])
                            elif kind == "quote":
                                return data  # 页面随后从服务器读取原报价。
                            elif kind == "result":
                                run["result"] = data  # 等终态再保存到页面历史。
                            elif kind in ("done", "failed"):
                                return run["result"]
                            run["cursor"] = data["seq"]  # 处理成功后才前移。
            except httpx.TransportError:
                status.caption("正在恢复连接…")
        response = client.get(path)  # 旧运行或多次断流时回查已落库的结果。
        response.raise_for_status()
        result = response.json()
        if result["status"] in ("queued", "running"):
            raise httpx.ReadError("运行尚未结束")
        return result
