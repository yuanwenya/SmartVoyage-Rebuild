# SmartVoyage Rebuild · 多智能体旅行助手

[快速启动](#quickstart) · [架构与技术栈](#architecture) · [源码阅读路线](#source) · [测试与验证](#tests)

用一句话提出多个旅行需求，主控将它们分发给天气、票务和模拟预订专家。网页按整句更新模型回答，断线后可以用事件编号继续读取。后端保存每轮的执行进度，重启时可从已完成的查询继续汇总。

> **所有预订均为模拟。** 项目不出票、不扣款、不修改真实库存。示例票价和日期用于本地验证，不代表当前可售情况。

## 可以试什么

| 在页面中输入 | 可观察到的行为 |
|---|---|
| 查询本地样例 2026-02-04 北京飞上海的 CA1521 商务舱票价和余票 | 票务专家通过 MCP 查询样例数据，展示来源与结果 |
| 查一下天气 | 参数不足时先追问城市或日期，可以在同一会话补充 |
| 查询明天北京的天气和北京到上海的火车票 | 主控并发分发只读查询。一个专家失败时保留其他专家的有效结果 |
| 推荐三个上海景点，按游览顺序排列 | 模型直接生成建议，页面随完整句子到达更新 |
| 模拟预订 航班 2026-02-04 CA1521 商务舱 2张 | 核对 5360 元样例报价，确认后创建演示订单并预占库存 |

### E07 模拟报价与确认

更新后重启 API 与网页。登录后点击“模拟订票报价”，或输入 `模拟预订 火车 2026-02-04 G8801 二等座 1张`。格式为“模拟预订 航班/火车/演出 日期 编号或艺人 舱位或票档 数字张数”。可以按顺序追加“总价不超过6000元”和“仅晴天”。天气按目的地或演出城市当日白天校验，数据缺失时不放行。不支持的格式会追问。

报价有效期 10 分钟。SSE 收到 quote 后停止订阅，运行保留 running。重新登录通过 POST /quotes/pending 读取当前用户的原报价。POST /runs/{rid}/decision 只接受 version 和布尔值 accept。旧版、过期、改价、余票不足均无法确认。拒绝或过期后重新申请报价。确认结果不明时不自动重试。

### E08 演示订单与库存

API 启动时执行 [四张订单表的迁移](SmartVoyage/sql/e08.sql)。确认报价后，[订单服务](SmartVoyage/orders/service.py) 在一个数据库事务内复核报价，扣减本地样例余票并保存订单、明细、预占和幂等记录。对同一成功确认的重试返回原订单号。页面“我的演示订单”可以查询并取消，取消只释放一次库存。

- `GET /orders` 获取当前用户最近 20 笔订单。
- `GET /orders/{oid}` 查询一笔订单。
- `POST /orders/{oid}/cancel` 取消并释放库存。
- 预占期限为 15 分钟，运行 E09 worker 后自动释放到期库存。独立 CLI 和早期 A2A 模拟示例仍只返回模拟文本。所有样例仅在本地数据库流转。

### E09 事件补发与到期取消

更新依赖后在仓库根目录启动 RabbitMQ，并在独立终端运行 worker。标准 API 启动会完成表迁移。API 在 RabbitMQ 暂停期间仍可把订单和事件提交至 MySQL。

```powershell
docker compose -f .\SmartVoyage\docker-compose.yml up -d --wait rabbitmq
.\.venv\Scripts\python.exe -B -m SmartVoyage.workers.run
```

RabbitMQ 仅在本机开放 5673，默认凭据用于本地教学。可在首次创建 RabbitMQ 数据卷前，通过项目 .env 设置 `SV_AMQP_USER` 和 `SV_AMQP_PASSWORD`。已有数据卷的账号需在 RabbitMQ 中管理。

[发件箱](SmartVoyage/workers/publisher.py) 周期扫描到期订单并重投未确认事件。[消费者](SmartVoyage/workers/consumer.py) 在事务提交后确认消息。同一消息重投时会识别消费记录。到期取消与手工取消共用释放 SQL。默认以 15 分钟预占期限和 worker 扫描频率为准，RabbitMQ 离线期间会积累待处理记录。

### E10 本机支付沙箱、退款与对账

在私有 .env 中配置随机 `SV_SANDBOX_SECRET`（至少 32 字节），重启 API 后在“我的演示订单”中使用“模拟支付”与“申请沙箱退款”。订单金额来自服务端快照，签名使用本地密钥。沙箱供应商使用独立账本和事务，本节不对接第三方商户，也不使用真实资金。

```powershell
.\.venv\Scripts\python.exe -B -m SmartVoyage.payments.worker refund
.\.venv\Scripts\python.exe -B -m SmartVoyage.payments.worker reconcile
```

退款命令作为独立 worker 常驻。对账命令为只读检查，报告商户未收到回调、金额或商户不符以及退款流水不同步。过期或关单后的迟到支付自动排队退款。已支付订单走退款流程，退款完成后释放库存。模拟支付按钮在本机调用同一验签处理器，测试也可用真实 HTTP 请求投递签名回调至 `POST /payments/sandbox/webhook`。

### E11 意图识别 LoRA 实验

从数据、训练、评测到应用回退的 [E11 实施记录与 34 步流程图](docs/E11-intent-lora.md)。

默认使用原有网关提示词识别意图和追问。E11 用 156 条自编样本训练本地分类器，按对话分组划分为 101 条训练、19 条验证、36 条测试。数据只包含合成输入。训练基座为 [Qwen2.5-0.5B](https://huggingface.co/Qwen/Qwen2.5-0.5B)，训练和推理脚本见 [training](SmartVoyage/training)。

在仓库根目录执行。下列 PyTorch 安装命令适用于本次验证的 Windows NVIDIA 环境，其他环境需选用对应的 PyTorch 2.6.0 安装包。首次训练需要下载基座权重。

```powershell
uv pip install --python .\.venv\Scripts\python.exe --index-url https://download.pytorch.org/whl/cu118 torch==2.6.0
uv pip install --python .\.venv\Scripts\python.exe -r .\SmartVoyage\training\requirements.txt
.\.venv\Scripts\python.exe -m SmartVoyage.training.train --epochs 4 --output SmartVoyage/runtime/intent/e11-v1
.\.venv\Scripts\python.exe -m SmartVoyage.training.evaluate baseline --output SmartVoyage/runtime/intent/baseline.json
.\.venv\Scripts\python.exe -m SmartVoyage.training.evaluate lora --adapter SmartVoyage/runtime/intent/e11-v1 --output SmartVoyage/runtime/intent/lora.json
```

基线命令使用现有模型配置。训练输出应为新目录。报告逐条记录预测、异常类型和耗时。

| 同一批 36 条留出样本 | 原提示词 | LoRA |
|---|---:|---:|
| 意图宏 F1 | 1.0000 | 0.5404 |
| 缺参追问召回 | 15/16 | 12/16 |
| 误判为订票的比例 | 0/32 | 1/32 |
| 单条平均耗时 | 7,664.2 ms | 60.6 ms |

基线耗时含网关调用和限流重试，LoRA 耗时为 RTX 3050 上模型载入后的分类耗时。上表评测的是两个分类器各自的原始结果。启用应用侧回退规则后，36 条里有 0 条由该适配器接管，因此保持默认提示词。要复测候选版本，可在进程环境或项目私有 `.env` 中设置 `SV_INTENT_ADAPTER=e11-v1` 并重启。应用只接受概率达到 0.8 的单个、无需追问的只读意图。有会话历史、订票措辞、相对日期或模型异常时走原提示词。清空变量并重启即可回退。

### E12 Docker 部署、观测与恢复

[Docker 编排、健康检查、日志关联和备份恢复](docs/E12-deployment.md) · [E12 十步教学与调用流程图](docs/E12-handbook.md)。

<a id="architecture"></a>

## 架构与技术栈

~~~mermaid
flowchart TD
    UI["Streamlit"] -->|POST /runs| API["FastAPI"]
    API -->|认证与限流| Redis[("Redis")]
    API -->|运行与消息| DB[("MySQL")]
    API --> Graph["LangGraph 主控"]
    Graph -->|retrieve| Knowledge["知识 MCP"] --> Vectors[("Milvus")]
    Graph --> Trip["itinerary 只读行程"] --> DB
    Graph --> Check[("SQLite 检查点")]
    Graph -->|A2A| Agents["天气 / 票务 / 模拟订单专家"]
    Agents -->|Function Calling| Tools["MCP 工具"]
    Tools --> DB
    Tools --> External["天气与铁路查询服务"]
    Graph -->|整句预览与最终结果| DB
    DB --> Stream["GET /runs/{rid}/events"]
    Stream -->|SSE| UI
~~~

| 技术 | 项目中的用途 |
|---|---|
| Python 3.11、LangChain、ChatOpenAI | 提示词、结构化意图识别、模型流式输出、多轮工具调用 |
| LangGraph、SqliteSaver | 九个业务节点、条件边、执行快照与恢复 |
| python-a2a、Flask | 专家任务分发与返回。只读查询额外提供 NDJSON 预览 |
| MCP、LangChain MCP Adapters | 发现和调用天气、票务、模拟订单工具，图节点通过 MCP 调用景点检索 |
| BGE-M3、Milvus | 1024 维向量、余弦检索、有效期过滤和原文引用 |
| FastAPI、Pydantic、Uvicorn、HTTPX | 请求校验、后台运行、SSE 推送与断线续读 |
| MySQL 8、Redis 7、Argon2 | 账号、会话、运行、事件、令牌、限流和短时缓存 |
| Streamlit、PowerShell、Docker Compose | 聊天页面、Windows 启停、数据库容器 |

<a id="quickstart"></a>

## 快速启动

推荐 Windows x64、PowerShell、Python 3.11 和带 Compose v2 的 Docker Desktop。先启动 Docker Desktop。准备一个支持流式输出和工具调用的 OpenAI 兼容模型服务，真实调用可能计费。

### 1. 获取代码并安装依赖

~~~powershell
git clone https://github.com/yuanwenya/SmartVoyage-Rebuild.git
Set-Location SmartVoyage-Rebuild
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r .\SmartVoyage\requirements.lock.txt
~~~

已经使用 uv 创建虚拟环境时，也可运行 `uv pip install --python .venv/Scripts/python.exe -r SmartVoyage/requirements.lock.txt`。

### 2. 创建本机配置

~~~powershell
if (!(Test-Path .\SmartVoyage\.env)) {
    Copy-Item .\SmartVoyage\.env.example .\SmartVoyage\.env
}
if (!(Test-Path .\SmartVoyage\config.ini)) {
    Copy-Item .\SmartVoyage\config.ini.example .\SmartVoyage\config.ini
}
~~~

在本机 `SmartVoyage/.env` 中填写下列变量。配置读取顺序为进程环境变量 → `.env` → `config.ini` → 代码默认值。已定义的空值也会覆盖 INI。

| 变量 | 配置说明 |
|---|---|
| `LLM_API_KEY`、`LLM_BASE_URL`、`LLM_MODEL` | 填写同一服务商的密钥、兼容接口地址和模型名称。模板中的公共接口可替换 |
| `MYSQL_PASSWORD`、`MYSQL_ROOT_PASSWORD` | 首次安装设置两个不同的强密码。已有数据卷须沿用初始化时的凭据 |
| `MYSQL_HOST`、`MYSQL_PORT`、`MYSQL_USER`、`MYSQL_DATABASE` | 首次运行建议保留模板默认值，初始化脚本针对本机 3309 端口的 travel_rag 数据库 |
| `SV_REDIS_PASSWORD`、`SV_READER_PASSWORD` | 首次初始化自动生成并保存至本地。保留生成的值，避免与已有服务不一致 |
| `QWEATHER_API_HOST`、`QWEATHER_API_KEY` | 可选的和风天气配置。主机字段只填域名 |

公开仓库只保留[环境变量模板](SmartVoyage/.env.example)和 [INI 模板](SmartVoyage/config.ini.example)。不要提交实际配置、令牌、数据库文件、日志或运行目录。

### 可选 · 首次建立景点知识库

[景点资料](SmartVoyage/knowledge/docs/star.json)仅用于教学。建库会将片段发给已配置的模型网关，查询时会发送问题。网关须支持 `/embeddings` 和默认模型 `bge-m3`，可用 `EMBEDDING_MODEL` 指定兼容的 1024 维模型。

```powershell
docker compose -f .\SmartVoyage\docker-compose.yml up -d --wait milvus
.\.venv\Scripts\python.exe -B -m SmartVoyage.knowledge.index
```

启动后试问“星桥园几点开门？”“星桥园可以露营吗？”“星桥园的夜游活动安排是什么？”。只有第一问能查到有效原文。更新资料后重新执行建库命令，内容未变会跳过，换版后旧集合保留在本地。未建库时普通推荐仍可用，依赖检索的问题会提示服务不可用。

### 混合检索与行程规划

登录后在侧栏选择「知识检索方式」。使用默认设置时省略 `mode`，后端默认执行 `rerank`。也可以在 `POST /runs` 的 JSON 请求体中提交 `{"prompt":"星桥园预约和步行攻略","mode":"hybrid"}`。可选值为 `vector`（向量）、`hybrid`（向量与 BM25+ 融合）、`rerank`（融合后重排）。模式只影响景点知识问答和行程攻略，随本轮检查点保存，不改变 URL。

建库后运行 `.\.venv\Scripts\python.exe -B -m SmartVoyage.eval.compare`。固定的 [12 条问题](SmartVoyage/eval/questions.json) 对应 star.json v2.0 默认片段编号，换库或改切片后要重新标注。问题一次批量向量化。比较向量、jieba 搜索分词 + rank-bm25 的 BM25Plus + RRF、融合加主题规则重排的候选 Recall@2、MRR 和平均检索耗时。无答案问题另计主题过滤拒答数。当前 BM25+ 每次读取有效片段，适用于最多 16000 条的小集合。

启动服务后可问“请用历史样例规划 2026-02-04 从北京到上海游览星桥园的两天单人行程，总预算 3000 元，不订票。”接着说“改成三天，总预算改为 4000 元”。[行程节点](SmartVoyage/workflow/trip.py) 使用虚构攻略与本地天气、车票和机票样例，按单人单程、1 至 7 天计算。每日额度是预算分配，未报价费用需要另行核实，不执行下单。

从 E05 升级时重新安装锁定依赖并执行建库命令。在同一座教学城市上海提供星桥园、澄水工坊、风帆展馆和青杉湿地四份虚构资料。可不指定景点，例如“从北京到上海，2026-02-04 起玩两天，总预算 3000 元，第一天喜欢陶艺，第二天想观鸟”。程序按天气、到达时间和闭馆日筛选每日候选，模型选择每天最多一个景点并生成玩法。程序复核选择，按实际选中的资料编号。无匹配资料会追问，未核实的交通价格不会补造。模型生成的活动描述仍需核实。

### 3. 启动服务

从仓库根目录执行，下文命令均使用同一工作目录。

~~~powershell
& .\SmartVoyage\启动SmartVoyage.bat -NoBrowser
~~~

脚本启动并检查本地数据库与各项服务。首次下载镜像及导入样例需要时间。进入 [聊天页面](http://127.0.0.1:8501)，注册账号并登录。用户名为 3–48 位字母、数字或下划线，密码为 12–128 位。也可以打开 [API 文档](http://127.0.0.1:8010/docs) 或 [健康检查](http://127.0.0.1:8010/health)。

| 服务 | 本机默认端口 |
|---|---|
| 网页 / 后端 API | 8501 / 8010 |
| 天气 / 票务 / 模拟订单 A2A | 5005 / 5006 / 5007 |
| 天气 / 票务 / 模拟订单 MCP | 8002 / 8001 / 8003，路径均为 `/mcp` |
| 知识 MCP / Milvus | 8004（`/mcp`） / 19530 |
| MySQL / Redis | 3309 / 6389 |

**常见问题**

- 没有天气记录时，运行 `.\.venv\Scripts\python.exe -m SmartVoyage.utils.spider_weather --city 北京`。实时天气和铁路查询依赖网络与上游服务。
- MySQL 初始化 SQL 只在首次创建空数据卷时自动执行。已有数据卷不会因修改模板而重建。若出现连接错误，先检查端口、原始凭据和 `SmartVoyage/runtime/logs`。
- 网页端口被占用时，停止旧实例并在启动命令末尾加 `-WebPort 8502`。业务 API 与专家服务使用固定端口。

### 4. 停止服务

~~~powershell
& .\SmartVoyage\停止SmartVoyage.bat
# 如需同时暂停本项目的数据库容器，保留数据卷
docker compose -f .\SmartVoyage\docker-compose.yml stop mysql redis milvus
~~~

<a id="source"></a>

## 源码阅读路线

| 顺序 | 入口 | 重点 |
|---|---|---|
| 1 | [app.py](SmartVoyage/app.py) · [subscriber.py](SmartVoyage/utils/subscriber.py) | 页面提交一次问题，使用同一 run_id 订阅和重连 |
| 2 | [auth.py](SmartVoyage/api/auth.py) · [runs.py](SmartVoyage/api/routes/runs.py) | 令牌认证、用户归属、后台执行与并发限制 |
| 3 | [chat.py](SmartVoyage/services/chat.py) · [状态](SmartVoyage/workflow/state.py) · [节点](SmartVoyage/workflow/nodes.py) · [图](SmartVoyage/workflow/graph.py) | plan 识别意图，query 并行查询，collect 汇总，按需执行 order、retrieve 和 attraction，finish 形成答复 |
| 4 | [A2A 专家](SmartVoyage/a2a_server) · [MCP 工具](SmartVoyage/mcp_server) | 专家自主选择工具、执行工具调用循环并返回结果 |
| 5 | [会话事务](SmartVoyage/services/session.py) · [事件存储](SmartVoyage/services/events.py) · [SSE 路由](SmartVoyage/api/routes/events.py) | 保存运行结果，通过 Last-Event-ID 读取后续事件 |

**HTTP 调用顺序**　先通过 `POST /auth/register` 和 `POST /auth/login` 获取登录令牌。携带 Bearer 令牌调用 `POST /runs`，请求体为 `{"prompt":"推荐上海景点"}`。返回 202 后保存 run_id 和 session_id，后续对话复用 session_id。用 `GET /runs/{rid}/events` 接收 status、preview、result、done 或 failed，使用 `GET /runs/{rid}` 回查终态。

<a id="tests"></a>

## 测试与验证

先启动 MySQL、Redis 并完成初始化。建议使用独立测试数据卷，集成测试会创建和清理临时用户。

~~~powershell
.\.venv\Scripts\python.exe -B -m unittest discover -s SmartVoyage/test -p "*test*.py"
~~~

[测试目录](SmartVoyage/test)覆盖专家调用、错误传播、会话隔离、事件续读、图恢复、景点检索和模拟订单保护。可选的 `python -m SmartVoyage.test.live_model` 使用本地配置调用真实模型，可能产生费用。

## 实现边界

- 当前是单实例本机应用。SQLite 检查点按用户和运行隔离，MySQL 保存终态后清理。中断时未完成的只读查询可能重跑，结果不明的订单不会自动重发。
- SSE 支持按序号续读。浏览器会话完全丢失或服务重启时间超过重连窗口时，可能需要重新登录并回查运行。
- 普通景点推荐由模型生成。景点知识检索仅提供虚构教学资料，依赖景点名和主题词匹配。登录后的订票条件由程序核验。出行前请自行核实。

## 来源

基于 [SmartVoyage 教学项目的指定版本](https://github.com/Yuan-g-m/SmartVoyage/tree/55c1dc7d8616ded34845ac299f960f13faaeeca8) 重新组织和扩展，保留上游来源说明。
