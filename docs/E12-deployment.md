# E12 Docker 部署、观测与恢复

旧的 Windows 启停方式继续使用原来的 Compose 文件。E12 从仓库根目录启动独立项目，默认命名为 `smartvoyage-e12`。应用容器使用同一镜像，单独运行 API、网页、MCP、A2A 和 worker。容器之间通过 Compose 服务名通信。默认仅在本机公开 8010 和 8501。API 的 SQLite 检查点使用专用卷，维持单实例恢复。

```mermaid
flowchart LR
    UI["Streamlit :8501"] --> API["FastAPI :8010"]
    API --> A2A["天气、票务、订单 A2A"]
    A2A --> MCP["天气、票务、订单 MCP"]
    API --> K["知识 MCP"]
    K --> MV[("Milvus")]
    API --> R[("Redis")]
    API --> DB[("MySQL")]
    API --> CK[("SQLite 检查点卷")]
    MCP --> DB
    W["订单 worker"] --> B[("RabbitMQ")]
    W --> DB
    P["退款 worker"] --> DB
    M["migrate 一次性任务"] --> DB
```

## 启动和就绪检查

1. 复制 `SmartVoyage/.env.example` 到本机私有 `SmartVoyage/.env`，或复用已有的文件。填写 MySQL 普通账号及密码、不同的 MySQL 管理密码、`SV_READER_PASSWORD`、`SV_REDIS_PASSWORD`、`SV_AMQP_PASSWORD` 和 `SV_SANDBOX_SECRET`。前两个服务专用密码可用 32 字符以上的随机十六进制串。支付沙箱密钥至少 32 字节。准备原有网关配置以验证问答和行程。有本机端口冲突时，在同一文件设置 `SV_PUBLIC_API_PORT` 和 `SV_PUBLIC_WEB_PORT`。
2. 从仓库根目录运行下面的命令。首次部署使用新数据卷，MySQL 种子脚本创建票务样例和只读账号，`migrate` 重用 E02、E03、E08–E10 的迁移代码。

```powershell
docker compose --env-file SmartVoyage/.env -f compose.e12.yml build api
docker compose --env-file SmartVoyage/.env -f compose.e12.yml up -d --wait
docker compose --env-file SmartVoyage/.env -f compose.e12.yml ps -a
Invoke-RestMethod http://127.0.0.1:8010/ready
```

`/health` 保留原接口的 Redis 检查和返回格式。`/ready` 还会用应用账号查询运行、事件、订单和支付表。MCP 用 `tools/list` 检查自身工具目录，A2A 检查专家卡片。启动探测不请求外部模型。Milvus 就绪表示数据库可读写；知识问答还需要完成索引：

```powershell
docker compose --env-file SmartVoyage/.env -f compose.e12.yml run --rm index
```

索引需要配置支持 `/embeddings` 的网关。站点问答和条件行程规划还依赖 Chat Completions。铁路和实时天气是单独的外部依赖。

## 关联日志

容器里的应用日志使用 JSON。用 `compose logs` 查事件，先从 `run.queued` / `run.started` 取 `session_id` 和 `run_id`，再从 `a2a.dispatched` 取 `task_id`，用它关联专家的 `a2a.received`。MCP 接收到调用后，`mcp.dispatched` 和 `mcp.received` 使用同一个 `tool_request_id`。一个 MCP 会话可以执行多轮工具。同一会话内的工具调用共用该请求号。知识检索从业务节点直接生成 MCP 请求号。

`order.created` 关联 `run_id` 和 `order_id`，`payment.callback_recorded` 和 `payment.refund_recorded` 关联 `order_id` 与 `payment_id`。这些关联日志只收集随机业务编号和固定事件名。

```powershell
docker compose --env-file SmartVoyage/.env -f compose.e12.yml logs --no-color api ticket-a2a ticket-mcp
```

## 回归、备份和恢复

只在教学验收栈上运行 HTTP 脚本。它会注册账号、确认样例报价并完成本机沙箱支付。私有账户文件放在 Git 忽略的目录内，以便恢复后使用同一账号验证。

```powershell
python -m SmartVoyage.deployment.smoke --url http://127.0.0.1:8010 --account SmartVoyage/runtime/e12-account.json
```

需要验证真实资料问答和条件行程时，建库后在同一次新账号命令追加 `--live-model`。复查已有订单时加 `--check-existing`。

```powershell
python -m SmartVoyage.deployment.backup backup --project smartvoyage-e12 SmartVoyage/runtime/e12-backup.zip
python -m SmartVoyage.deployment.backup restore --project smartvoyage-e12-restore SmartVoyage/runtime/e12-backup.zip
docker compose --env-file SmartVoyage/.env -p smartvoyage-e12 -f compose.e12.yml stop web api
docker compose --env-file SmartVoyage/.env -p smartvoyage-e12-restore -f compose.e12.yml up -d --wait
python -m SmartVoyage.deployment.smoke --url http://127.0.0.1:8010 --account SmartVoyage/runtime/e12-account.json --check-existing
```

备份时短暂停止 API、订单写入服务和后台 worker，导出 MySQL 逻辑数据和 SQLite 检查点，再恢复原先正在运行的写入服务。恢复要求一个有独立名称的全新 Compose 项目，并使用相同的凭据配置；启动前会将未消费的 MySQL 发件箱事件恢复为待投递状态。Redis 登录态需重新登录，Milvus 索引用原资料重建，RabbitMQ 队列由 MySQL 事件重建。保留原备份和环境变量文件，分别妥善存放；仅恢复可信的备份。原项目停用端口后，新项目可使用相同端口，也可通过配置给恢复项目分配另一组端口。

## 本机验收记录

| 场景 | 实测结果 |
|---|---|
| 空数据卷部署 | 应用镜像构建完成，迁移成功，网页、API、数据库及 MCP/A2A 就绪检查通过。 |
| 资料问答 | 网关 BGE-M3 成功生成向量，Milvus 导入 7 个片段。星桥园问题返回 09:00，并引用原文。 |
| 条件行程 | 真实网关返回北京至上海的 2 天、3000 元行程，包含本地航班样例及攻略引用。空库没有该日天气样例，答复标注待核实。 |
| 沙箱订单 | 用历史样例确认一张 CA1521 商务舱，模拟支付成功，余票由 8 变成 7。 |
| 重启与空项目恢复 | 重启 API 后，已支付订单和原待确认报价继续存在。备份恢复到独立空项目后，再次核对已支付、余票 7、待确认报价版本一致。 |
| 恢复后退款 | 恢复项目内申请退款，退款流水完成，订单取消，原票余量由 7 恢复到 8。 |
| 跨服务日志 | 恢复项目发起实际票务查询，通过同一会话、Run、A2A 任务和 MCP 请求号核对收发记录；查询返回 CA1521 商务舱 2680 元和余票 8。 |
| 回归 | 96 项测试通过。 |

外部依赖中，本次 E12 已验证真实模型网关的 Chat Completions 和 BGE-M3 Embeddings。实时铁路、实时和风天气及第三方支付未纳入验收。支付使用项目本机沙箱。
