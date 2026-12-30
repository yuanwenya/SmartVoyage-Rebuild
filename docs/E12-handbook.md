<a id="e12"></a>

# E12　容器部署、观测与回归

[十步调用流程图](#e12-flow) · [同一输入的三类结果](#e12-cases) · [执行命令和分层验收](#e12-check)

固定案例是「查询本地样例 2026-02-04 北京飞上海 CA1521 航班的商务舱票价和余票」。预期网页显示价格、余票和来源；无匹配时提示核对条件，数据库故障时保留明确错误。支付与恢复另起一条明确的模拟预订并确认报价，用于验证写入链路。

先准备 Docker Engine、Compose、项目依赖和私有环境变量。应用、管理和票务只读账号各自从部署配置取值；真实知识和行程验证还需要能调用 Chat Completions 及 Embeddings 的网关。

以下标明新增、修改和复用。新增文件列完整源码；较大的已有模块按相关函数完整展示，并补充关联配置。代码注释放在对应语句旁，教学摘录保留实际代码的语义。

<a id="e12-flow"></a>

### 十步调用总图

实线表示启动条件或业务调用。虚线表示关联日志、运维或结果核对。第 09、10 步由独立命令进入。

~~~mermaid
---
config:
  theme: base
  htmlLabels: false
  markdownAutoWrap: false
  themeVariables:
    fontFamily: 'Microsoft YaHei, Noto Sans CJK SC, sans-serif'
    fontSize: 16px
    lineColor: '#475569'
  flowchart:
    curve: linear
    nodeSpacing: 32
    rankSpacing: 32
    wrappingWidth: 420
---
flowchart TB
    subgraph Startup["启动顺序 01–04"]
        direction TB
        build["01 构建共享镜像<br/>.dockerignore · Dockerfile"]
        compose["02 启动隔离栈<br/>compose.e12.yml → MySQL / Redis / RabbitMQ / Milvus"]
        migrate["03 从空库初始化<br/>00_init.sql → e12-reader.sh → migrate.py<br/>复用 E02、E03、E08–E10 SQL"]
        ready["04 就绪和容器连接<br/>api/main.py → /ready → Redis 与四张 MySQL 表<br/>services/storage.py<br/>workers/broker.py<br/>utils/subscriber.py"]
        build --> compose --> migrate --> ready
    end

    request(["用户：查 CA1521 商务舱价格和余票"])
    subgraph Serving["运行顺序 05–08"]
        direction TB
        run["05 POST /runs<br/>api/routes/runs.py → session.enqueue → 202<br/>后台 execute → deployment/trace.py 的 span"]
        choice{"LangGraph 识别业务意图"}
        dispatch["06 创建并派发 A2A Task<br/>services/chat.py → make_job → send_batch<br/>TaskClient 发送 NDJSON 查询"]
        agents["07 A2A 接收并调用 MCP<br/>a2a_server/ticket_server.py<br/>a2a_server/weather_server.py<br/>a2a_server/order_server.py"]
        tools["MCP 收到关联请求头<br/>mcp_ticket_server.py<br/>mcp_weather_server.py<br/>mcp_order_server.py → 对应业务工具"]
        tickets["CA1521 票务查询<br/>TicketService.execute_query → MySQL"]
        result{"三种工具结果"}
        shown["正常 2680 元 / 余票 8<br/>空匹配 INPUT_REQUIRED<br/>断库 FAILED / DATABASE_UNAVAILABLE"]
        returned["最终 Task → 主控 unpack 与状态写回<br/>API 的 SSE 或 GET /runs → 网页"]
        knowledge["知识与行程分支<br/>knowledge/client.py → mcp_knowledge_server.py<br/>knowledge/index.py 建库 → Milvus"]
        payment["08 另起模拟预订与确认<br/>orders/service.py → order_id<br/>payments/service.py → payment_id 与退款<br/>workers/broker.py → RabbitMQ 订单事件"]
        log["08 容器 JSON 日志<br/>trace.py → create_logger.py → Docker 日志<br/>Session / Run / Task / MCP / Order / Payment"]
        run --> choice
        choice -->|票务、天气等专家| dispatch --> agents --> tools
        tools -->|本例为机票| tickets --> result --> shown --> returned
        choice -->|景点与行程| knowledge
        choice -->|标准报价命令及后续确认| payment
        dispatch -.->|任务号| log
        tools -.->|MCP 请求号| log
        payment -.->|订单与支付号| log
    end

    subgraph Operations["独立运维 09–10"]
        direction TB
        backup["09 备份与空项目恢复<br/>deployment/backup.py<br/>deployment/checkpoints.py<br/>暂停写入 → MySQL + SQLite → 恢复与补投"]
        verify["10 验收和回归<br/>deployment/smoke.py<br/>test_error_propagation.py<br/>查票、知识、行程、支付、重启、恢复与退款"]
        backup -.->|验收恢复后的业务状态| verify
    end

    ready -->|网页可接收业务| request --> run
    payment -.->|备份时核对订单和库存| backup
    returned -.->|核对业务返回| verify
    ready -.->|验证启动| verify

    classDef prep fill:#e0f2fe,color:#0c2944,stroke:#4380aa,stroke-width:1.4px;
    classDef business fill:#e0f7ef,color:#0f3a30,stroke:#488d7b,stroke-width:1.4px;
    classDef ops fill:#fef2d9,color:#50360e,stroke:#ae843b,stroke-width:1.4px;
    classDef audit fill:#ede9fe,color:#332162,stroke:#7c60bd,stroke-width:1.4px;
    classDef question fill:#ffffff,color:#182333,stroke:#64748b,stroke-width:1.4px;
    class build,compose,migrate,ready prep;
    class request,run,dispatch,agents,tools,tickets,shown,returned,knowledge,payment business;
    class log audit;
    class choice,result question;
    class backup,verify ops;
    style Startup fill:#f7fbff,stroke:#c2d9ed,color:#152e45
    style Serving fill:#f7fcfa,stroke:#bbdcd1,color:#17372f
    style Operations fill:#fffbf2,stroke:#e2d0a5,color:#48350d
~~~

[01 构建共享应用镜像](#e12-01) · [02 编排数据库、专家和网页](#e12-02) · [03 从空 MySQL 卷准备业务数据库](#e12-03) · [04 连接容器服务并等待 API 就绪](#e12-04) · [05 登记 Session、Run 与后台执行](#e12-05) · [06 在 LangGraph 中创建并派发 A2A Task](#e12-06) · [07 进入票务 A2A、MCP 和数据库，返回三种结果](#e12-07) · [08 把运行、订单和支付写进可关联的 JSON 日志](#e12-08) · [09 备份 MySQL 与 SQLite，恢复到空项目](#e12-09) · [10 执行 HTTP 验收，复盘正常、空结果与失败](#e12-10)

<a id="e12-01"></a>

### E12.01　构建共享应用镜像

App 镜像由 Dockerfile 创建，`.dockerignore` 先决定哪些文件会进入构建上下文。

编辑顺序是先新建 `Dockerfile`，再新建 `.dockerignore`。Docker Compose 的 `build api` 读取仓库根目录并构建供各应用容器共享的 `smartvoyage-e12:local`。运行时凭据由 Compose 注入。

构建时先装固定依赖，再复制应用，最后用 `voyage` 账号启动。首次尝试给 Windows 依赖行添加平台标记时受到 CRLF 行尾影响，改为构建时过滤整行 `pywin32` 后通过。

#### 新增 [Dockerfile](../Dockerfile)

~~~dockerfile
# 选择 Python Linux 基础镜像。
FROM python:3.11-slim-bookworm
# 及时输出 Python 日志并避免缓存文件。
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
# 将后续命令放在统一的应用目录。
WORKDIR /app
# 先复制锁定依赖以便复用构建缓存。
COPY SmartVoyage/requirements.lock.txt /tmp/requirements.txt
# 过滤 Windows 专属依赖再安装。
RUN sed '/^pywin32==/d' /tmp/requirements.txt > /tmp/linux.txt \
    && pip install --no-cache-dir -r /tmp/linux.txt
# 复制构建上下文中的项目源码。
COPY SmartVoyage /app/SmartVoyage
# 准备普通运行用户和可写目录。
RUN groupadd --gid 10001 voyage && useradd --uid 10001 --gid voyage --create-home voyage \
    && mkdir -p /app/SmartVoyage/runtime && chown -R voyage:voyage /app/SmartVoyage
# 限制应用以普通用户身份运行。
USER voyage
# 设置默认 API 启动入口，其他服务可覆盖。
CMD ["python", "-m", "SmartVoyage.api.main"]
~~~

#### 新增 [.dockerignore](../.dockerignore)

~~~text
# 先排除整个上下文，再放行所需源码。
**
# 开放镜像定义。
!Dockerfile
# 开放 SmartVoyage 源文件。
!SmartVoyage/
# 开放 SmartVoyage 源文件。
!SmartVoyage/**
# 排除本机凭据、缓存、测试或运行文件。
SmartVoyage/.env*
# 排除本机凭据、缓存、测试或运行文件。
SmartVoyage/config.ini*
# 排除本机凭据、缓存、测试或运行文件。
SmartVoyage/**/__pycache__
# 排除本机凭据、缓存、测试或运行文件。
SmartVoyage/**/*.pyc
# 排除本机凭据、缓存、测试或运行文件。
SmartVoyage/runtime
# 排除本机凭据、缓存、测试或运行文件。
SmartVoyage/logs
# 排除本机凭据、缓存、测试或运行文件。
SmartVoyage/test
# 排除本机凭据、缓存、测试或运行文件。
SmartVoyage/docker/volumes
~~~

<a id="e12-02"></a>

### E12.02　编排数据库、专家和网页

需要共享镜像、Docker Compose 和私有配置。`--env-file` 供 Compose 解析变量，`env_file:` 将配置传给应用容器，`environment:` 显式覆盖容器变量。

新建 `compose.e12.yml`。`api` 单独声明 `build`，其余服务引用同名镜像。MySQL、Redis、RabbitMQ、Milvus、四个 MCP、三个 A2A、API、网页和后台任务依赖见完整 YAML。

启动时等依赖健康，迁移服务要成功退出。运行时浏览器经网页进入 API，再由容器服务名走 A2A、MCP 和 MySQL。早期共享锚点里的 `build` 曾导致并行导出同名镜像冲突，已替换成只构建 API 镜像。

#### 新增 [compose.e12.yml](../compose.e12.yml)

~~~yaml
# Compose 根据项目名隔离网络、容器及数据卷。
name: smartvoyage-e12

# 应用角色通过 YAML 锚点复用镜像、网络地址和日志配置。
x-app: &app
  image: smartvoyage-e12:local
  pull_policy: never
  init: true
  env_file: ${SV_DEPLOY_ENV_FILE:-./SmartVoyage/.env}
  # 配置直接注入当前容器，以这里的值覆盖同名 env_file 项。
  environment:
    MYSQL_HOST: mysql
    MYSQL_PORT: "3306"
    MYSQL_DATABASE: travel_rag
    MYSQL_ROOT_PASSWORD: ""
    SV_BIND_HOST: 0.0.0.0
    SV_REDIS_HOST: redis
    SV_REDIS_PORT: "6379"
    SV_AMQP_HOST: rabbitmq
    SV_AMQP_PORT: "5672"
    SV_MILVUS_URL: http://milvus:19530
    SV_API_URL: http://api:8010
    SV_KNOWLEDGE_MCP_URL: http://knowledge-mcp:8004/mcp
    SV_WEATHER_MCP_URL: http://weather-mcp:8002/mcp
    SV_TICKET_MCP_URL: http://ticket-mcp:8001/mcp
    SV_ORDER_MCP_URL: http://order-mcp:8003/mcp
    SV_WEATHER_A2A_URL: http://weather-a2a:5005
    SV_TICKET_A2A_URL: http://ticket-a2a:5006
    SV_ORDER_A2A_URL: http://order-a2a:5007
    SV_LOG_JSON: "1"
    SV_INTENT_ADAPTER: ""
    LOG_FILE: /app/SmartVoyage/runtime/service.log
  logging:
    driver: json-file
    options: {max-size: "10m", max-file: "3"}
  restart: unless-stopped

x-probe: &probe
  interval: 5s
  timeout: 5s
  retries: 24

services:
  mysql:
    image: mysql:8.0
    # 配置直接注入当前容器，以这里的值覆盖同名 env_file 项。
    environment:
      MYSQL_ROOT_PASSWORD: ${MYSQL_ROOT_PASSWORD:?set MYSQL_ROOT_PASSWORD}
      MYSQL_USER: ${MYSQL_USER:?set MYSQL_USER}
      MYSQL_PASSWORD: ${MYSQL_PASSWORD:?set MYSQL_PASSWORD}
      MYSQL_DATABASE: travel_rag
      SV_READER_PASSWORD: ${SV_READER_PASSWORD:?set SV_READER_PASSWORD}
    # 持久卷和只读配置挂载。
    volumes:
      - mysql:/var/lib/mysql
      - ./SmartVoyage/docker/mysql-init/00_init.sql:/docker-entrypoint-initdb.d/00_init.sql:ro
      - ./SmartVoyage/docker/e12-reader.sh:/docker-entrypoint-initdb.d/10_reader.sh:ro
    # 探测该角色真正可以提供的服务。
    healthcheck:
      <<: *probe
      test:
        - CMD-SHELL
        - >-
          MYSQL_PWD="$$MYSQL_PASSWORD" mysql --protocol=TCP -h 127.0.0.1
          -u "$$MYSQL_USER" -D travel_rag -Nse 'SELECT id FROM train_tickets LIMIT 1'
  redis:
    image: redis:7-alpine
    # 配置直接注入当前容器，以这里的值覆盖同名 env_file 项。
    environment:
      REDISCLI_AUTH: ${SV_REDIS_PASSWORD:?set SV_REDIS_PASSWORD}
    # 覆盖镜像默认命令，启动当前角色。
    command:
      - sh
      - -ec
      - |
        umask 077
        case "$$REDISCLI_AUTH" in (*[!a-zA-Z0-9]*|'') exit 1;; esac
        [ "$${#REDISCLI_AUTH}" -ge 32 ]
        printf 'requirepass %s\nsave ""\nappendonly no\n' "$$REDISCLI_AUTH" > /tmp/sv-redis.conf
        exec redis-server /tmp/sv-redis.conf
    # 探测该角色真正可以提供的服务。
    healthcheck:
      <<: *probe
      test: ["CMD", "redis-cli", "ping"]
  rabbitmq:
    image: rabbitmq:4.1-management
    # 配置直接注入当前容器，以这里的值覆盖同名 env_file 项。
    environment:
      RABBITMQ_DEFAULT_USER: ${SV_AMQP_USER:-voyage_worker}
      RABBITMQ_DEFAULT_PASS: ${SV_AMQP_PASSWORD:?set SV_AMQP_PASSWORD}
    # 持久卷和只读配置挂载。
    volumes: [rabbit:/var/lib/rabbitmq]
    # 探测该角色真正可以提供的服务。
    healthcheck:
      <<: *probe
      test: ["CMD", "rabbitmq-diagnostics", "-q", "ping"]
  milvus:
    image: milvusdb/milvus:v2.5.16
    # 覆盖镜像默认命令，启动当前角色。
    command: ["milvus", "run", "standalone"]
    # 配置直接注入当前容器，以这里的值覆盖同名 env_file 项。
    environment:
      ETCD_USE_EMBED: "true"
      ETCD_DATA_DIR: /var/lib/milvus/etcd
      ETCD_CONFIG_PATH: /milvus/configs/embedEtcd.yaml
      COMMON_STORAGETYPE: local
    # 持久卷和只读配置挂载。
    volumes:
      - milvus:/var/lib/milvus
      - ./SmartVoyage/docker/embedEtcd.yaml:/milvus/configs/embedEtcd.yaml:ro
    # 探测该角色真正可以提供的服务。
    healthcheck:
      <<: *probe
      test: ["CMD", "curl", "-f", "http://127.0.0.1:9091/healthz"]

  migrate:
    <<: *app
    # 覆盖镜像默认命令，启动当前角色。
    command: ["python", "-m", "SmartVoyage.deployment.migrate"]
    restart: "no"
    # 健康或迁移成功退出后才启动下游。
    depends_on:
      mysql: {condition: service_healthy}

  weather-mcp:
    <<: *app
    # 覆盖镜像默认命令，启动当前角色。
    command: ["python", "-m", "SmartVoyage.mcp_server.mcp_weather_server"]
    # 健康或迁移成功退出后才启动下游。
    depends_on: {migrate: {condition: service_completed_successfully}}
    # 探测该角色真正可以提供的服务。
    healthcheck:
      <<: *probe
      test: ["CMD", "python", "-m", "SmartVoyage.utils.check_services", "8002"]
  ticket-mcp:
    <<: *app
    # 覆盖镜像默认命令，启动当前角色。
    command: ["python", "-m", "SmartVoyage.mcp_server.mcp_ticket_server"]
    # 健康或迁移成功退出后才启动下游。
    depends_on: {migrate: {condition: service_completed_successfully}, redis: {condition: service_healthy}}
    # 探测该角色真正可以提供的服务。
    healthcheck:
      <<: *probe
      test: ["CMD", "python", "-m", "SmartVoyage.utils.check_services", "8001"]
  order-mcp:
    <<: *app
    # 覆盖镜像默认命令，启动当前角色。
    command: ["python", "-m", "SmartVoyage.mcp_server.mcp_order_server"]
    # 健康或迁移成功退出后才启动下游。
    depends_on: {migrate: {condition: service_completed_successfully}}
    # 探测该角色真正可以提供的服务。
    healthcheck:
      <<: *probe
      test: ["CMD", "python", "-m", "SmartVoyage.utils.check_services", "8003"]
  knowledge-mcp:
    <<: *app
    # 覆盖镜像默认命令，启动当前角色。
    command: ["python", "-m", "SmartVoyage.mcp_server.mcp_knowledge_server"]
    # 持久卷和只读配置挂载。
    volumes: [knowledge:/app/SmartVoyage/runtime]
    # 健康或迁移成功退出后才启动下游。
    depends_on: {milvus: {condition: service_healthy}}
    # 探测该角色真正可以提供的服务。
    healthcheck:
      <<: *probe
      test: ["CMD", "python", "-m", "SmartVoyage.utils.check_services", "8004"]
  index:
    <<: *app
    profiles: [tools]
    # 覆盖镜像默认命令，启动当前角色。
    command: ["python", "-m", "SmartVoyage.knowledge.index"]
    restart: "no"
    # 持久卷和只读配置挂载。
    volumes: [knowledge:/app/SmartVoyage/runtime]
    # 健康或迁移成功退出后才启动下游。
    depends_on: {milvus: {condition: service_healthy}}

  weather-a2a:
    <<: *app
    # 覆盖镜像默认命令，启动当前角色。
    command: ["python", "-m", "SmartVoyage.a2a_server.weather_server"]
    # 健康或迁移成功退出后才启动下游。
    depends_on: {weather-mcp: {condition: service_healthy}}
    # 探测该角色真正可以提供的服务。
    healthcheck:
      <<: *probe
      test: ["CMD", "python", "-m", "SmartVoyage.utils.check_services", "5005"]
  ticket-a2a:
    <<: *app
    # 覆盖镜像默认命令，启动当前角色。
    command: ["python", "-m", "SmartVoyage.a2a_server.ticket_server"]
    # 健康或迁移成功退出后才启动下游。
    depends_on: {ticket-mcp: {condition: service_healthy}}
    # 探测该角色真正可以提供的服务。
    healthcheck:
      <<: *probe
      test: ["CMD", "python", "-m", "SmartVoyage.utils.check_services", "5006"]
  order-a2a:
    <<: *app
    # 覆盖镜像默认命令，启动当前角色。
    command: ["python", "-m", "SmartVoyage.a2a_server.order_server"]
    # 健康或迁移成功退出后才启动下游。
    depends_on: {order-mcp: {condition: service_healthy}, ticket-a2a: {condition: service_healthy}}
    # 探测该角色真正可以提供的服务。
    healthcheck:
      <<: *probe
      test: ["CMD", "python", "-m", "SmartVoyage.utils.check_services", "5007"]

  api:
    <<: *app
    build: .
    # 持久卷和只读配置挂载。
    volumes: [checkpoints:/app/SmartVoyage/runtime]
    # 健康或迁移成功退出后才启动下游。
    depends_on:
      migrate: {condition: service_completed_successfully}
      redis: {condition: service_healthy}
      weather-a2a: {condition: service_healthy}
      ticket-a2a: {condition: service_healthy}
      order-a2a: {condition: service_healthy}
      knowledge-mcp: {condition: service_healthy}
    # 宿主机回环端口映射。
    ports: ["127.0.0.1:${SV_PUBLIC_API_PORT:-8010}:8010"]
    stop_grace_period: 45s
    # 探测该角色真正可以提供的服务。
    healthcheck:
      <<: *probe
      test: ["CMD", "python", "-c", "from urllib.request import urlopen; urlopen('http://127.0.0.1:8010/ready', timeout=4).close()"]
  web:
    <<: *app
    # 覆盖镜像默认命令，启动当前角色。
    command: ["streamlit", "run", "SmartVoyage/app.py", "--server.address=0.0.0.0", "--server.headless=true"]
    # 健康或迁移成功退出后才启动下游。
    depends_on: {api: {condition: service_healthy}}
    # 宿主机回环端口映射。
    ports: ["127.0.0.1:${SV_PUBLIC_WEB_PORT:-8501}:8501"]
    # 探测该角色真正可以提供的服务。
    healthcheck:
      <<: *probe
      test: ["CMD", "python", "-m", "SmartVoyage.utils.check_services", "8501"]
  worker:
    <<: *app
    # 覆盖镜像默认命令，启动当前角色。
    command: ["python", "-m", "SmartVoyage.workers.run"]
    # 健康或迁移成功退出后才启动下游。
    depends_on: {migrate: {condition: service_completed_successfully}, rabbitmq: {condition: service_healthy}}
  refund:
    <<: *app
    # 覆盖镜像默认命令，启动当前角色。
    command: ["python", "-m", "SmartVoyage.payments.worker", "refund"]
    # 健康或迁移成功退出后才启动下游。
    depends_on: {migrate: {condition: service_completed_successfully}}
# 持久卷和只读配置挂载。
volumes:
  mysql:
  rabbit:
  milvus:
  knowledge:
  checkpoints:
~~~

<a id="e12-03"></a>

### E12.03　从空 MySQL 卷准备业务数据库

空卷首次初始化时，由 MySQL 镜像按容器内文件名依次执行 `00_init.sql` 和 `10_reader.sh`。前者是 R02 落库后的教学种子，后者对应 E12 新建 `e12-reader.sh`。

账号脚本用容器自己的管理员密码给 `sv_query` 授予四张样例表 SELECT；应用用另一账号写会话、运行、订单。已有卷重启不重复初始化账号；仅改环境变量不更新库内密码。

MySQL 健康后，`migrate.py` 调用应用事务，执行 E02 SQL，接着复用 E03 事件和 E08–E10 订单迁移。退出 0 才放行下游。部分 MySQL DDL 会隐式提交，失败不能假定整个批次回滚。

#### 新增 [SmartVoyage/docker/e12-reader.sh](../SmartVoyage/docker/e12-reader.sh)

~~~sh
#!/bin/sh
# 命令失败或变量缺失时停止首次初始化。
set -eu
# 检查只读账号密码允许的字符。
case "$SV_READER_PASSWORD" in (*[!a-zA-Z0-9]*|'') exit 1;; esac
# 检查最小长度。
[ "${#SV_READER_PASSWORD}" -ge 32 ]
# 将当前容器管理密码交给 mysql 进程执行固定授权 SQL。
MYSQL_PWD="$MYSQL_ROOT_PASSWORD" mysql -u root <<SQL
CREATE USER IF NOT EXISTS 'sv_query'@'%' IDENTIFIED BY '$SV_READER_PASSWORD';
GRANT SELECT ON travel_rag.weather_data TO 'sv_query'@'%';
GRANT SELECT ON travel_rag.flight_tickets TO 'sv_query'@'%';
GRANT SELECT ON travel_rag.train_tickets TO 'sv_query'@'%';
GRANT SELECT ON travel_rag.concert_tickets TO 'sv_query'@'%';
SQL
~~~

#### 新增 [SmartVoyage/deployment/migrate.py](../SmartVoyage/deployment/migrate.py)

~~~python
"""Apply repository migrations with the application account, after MySQL seeds an empty volume."""
from pathlib import Path

from SmartVoyage.orders.repository import setup as setup_orders
from SmartVoyage.services.events import setup as setup_events
from SmartVoyage.services.storage import transaction


# 从上游调用进入 main，形参取自本段所述调用点。
def main():
    sql = Path(__file__).resolve().parents[1] / "sql" / "e02.sql"
    # 在同一资源作用域执行下面的调用，离开作用域时自动收尾。
    with transaction() as cursor:
        for statement in sql.read_text(encoding="utf-8").split(";"):
            if statement.strip():
                cursor.execute(statement)
    setup_events()
    setup_orders()


if __name__ == "__main__":
    main()
~~~

<a id="e12-04"></a>

### E12.04　连接容器服务并等待 API 就绪

需要迁移成功、Redis 认证可用，以及专家进程通过自己的探测。Compose 访问容器内 `/ready`，Web 等待这个探测成功。

修改 `api/main.py`，`/ready` 先直接调用原 `health()` 再读取四张业务表；监听地址来自 `SV_BIND_HOST`。容器绑定 `0.0.0.0`，宿主映射仅监听回环地址。

修改 `storage.py` 和 `subscriber.py` 的地址来源。`/ready` 成功返回 200；表有零行仍可就绪；Redis/MySQL 专用异常返回 503。票务工具自己的只读库连接要在查询时另验。

#### 修改 [SmartVoyage/api/main.py](../SmartVoyage/api/main.py)

~~~python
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
# 从上游调用进入 no_store，形参取自本段所述调用点。
async def no_store(request: Request, call_next):
    response = await call_next(request)  # 先让对应路由生成响应。
    response.headers["Cache-Control"] = "no-store"  # 避免中间缓存保留令牌和用户对话。
    return response


@app.exception_handler(RequestValidationError)
# 从上游调用进入 invalid，形参取自本段所述调用点。
async def invalid(request, exc):
    errors = [{"loc": e["loc"], "type": e["type"]} for e in exc.errors()]  # 不回显包含密码的原始请求。
    return JSONResponse({"detail": errors}, status_code=422)  # 仍保留校验失败的字段位置。


@app.exception_handler(RedisError)
@app.exception_handler(mysql.connector.Error)
# 从上游调用进入 unavailable，形参取自本段所述调用点。
async def unavailable(request, exc):
    return JSONResponse({"detail": "数据服务暂不可用"}, status_code=503)  # Redis 故障时禁止绕过登录。


@app.get("/health")
# 从上游调用进入 health，形参取自本段所述调用点。
def health():
    cache.ping()  # 令牌存储不可达时拒绝报告就绪。
    # 将计算出来的结果交回上游调用者。
    return {"status": "ok", "service": "SmartVoyage"}


@app.get("/ready")
# Compose 调用此入口；只有 Redis 和四张业务表可读才返回就绪。
def ready():
    """验证当前应用账号可读取业务迁移表。外部模型按需调用。"""
    # 复用 Redis PING；异常交给 FastAPI 的 503 处理器。
    health()
    # 在同一资源作用域执行下面的调用，离开作用域时自动收尾。
    with transaction() as cursor:
        for table in ("sv_runs", "sv_events", "sv_orders", "sv_payments"):
            cursor.execute(f"SELECT 1 FROM {table} LIMIT 1")
            # 消费当前查询的结果，空列表也可继续检查下一张表。
            cursor.fetchall()
    # 将计算出来的结果交回上游调用者。
    return {"status": "ready", "service": "SmartVoyage"}


if __name__ == "__main__":
    import uvicorn
    import socket
    # 在同一资源作用域执行下面的调用，离开作用域时自动收尾。
    with socket.socket() as sock:
        sock.bind((os.getenv("SV_BIND_HOST", "127.0.0.1"), 8010))  # 先占用端口，避免重复启动时误判现有任务已中断。
        setup_orders()  # 表迁移先于恢复中的订单查询。
        recover_runs()  # 单实例仅恢复安全节点，不重发订单。
        uvicorn.Server(uvicorn.Config(app, workers=1)).run(sockets=[sock])  # 使用已经绑定的套接字。
~~~

#### 修改 [SmartVoyage/services/storage.py](../SmartVoyage/services/storage.py)

~~~python
import os
from contextlib import contextmanager
import mysql.connector
from redis import Redis
from SmartVoyage.config import Config

# Redis 主机、端口与密码来自应用运行环境。
cache = Redis(host=os.getenv("SV_REDIS_HOST", "127.0.0.1"),
              port=int(os.getenv("SV_REDIS_PORT", "6389")), password=os.getenv("SV_REDIS_PASSWORD"),  # 仅连接本机 Compose 暴露的端口。
              decode_responses=True, socket_timeout=2, socket_connect_timeout=2)  # Redis 使用独立连接池。

@contextmanager  # 把生成器变成可以用 with 调用的事务。
# 从上游调用进入 transaction，形参取自本段所述调用点。
def transaction():
    with mysql.connector.connect(host=conf.host, port=conf.port, user=conf.user,  # 每次操作独立连接。
                                 password=conf.password, database=conf.database,
                                 use_pure=True, connection_timeout=5) as db:
        try:
            with db.cursor(dictionary=True) as cur:  # 按列名读取结果。
                yield cur  # 只在短事务内操作数据库，模型推理放到外面。
            db.commit()  # 所有操作成功才提交。
        except Exception:
            db.rollback()  # 任意语句失败时撤销本次写入。
            raise  # 继续上抛，避免接口误报成功。
~~~

#### 修改 [SmartVoyage/utils/subscriber.py](../SmartVoyage/utils/subscriber.py)

~~~python
import os
import json
import httpx

# 网页端客户端使用的 API 基地址由部署配置传入。
BASE = os.getenv("SV_API_URL", "http://127.0.0.1:8010")

# 从上游调用进入 request，形参取自本段所述调用点。
def request(path, token="", **body):
    headers = {"Authorization": "Bearer " + token} if token else {}
    # 在同一资源作用域执行下面的调用，离开作用域时自动收尾。
    with httpx.Client(base_url=BASE, headers=headers, trust_env=False, timeout=15) as client:
        response = client.post(path, json=body)  # 创建运行只发一次。
        response.raise_for_status()
        return response.json() if response.content else {}

# 从上游调用进入 follow，形参取自本段所述调用点。
def follow(token, run, preview, status):
    rid = run["run_id"]
    path = f"/runs/{rid}"
    # 在同一资源作用域执行下面的调用，离开作用域时自动收尾。
    with httpx.Client(base_url=BASE, headers={"Authorization": "Bearer " + token},
                      trust_env=False, timeout=20) as client:
        for attempt in range(3):  # 只重试订阅。
            try:
                headers = {"Last-Event-ID": str(run.get("cursor", 0))}
                # 在同一资源作用域执行下面的调用，离开作用域时自动收尾。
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
~~~

<a id="e12-05"></a>

### E12.05　登记 Session、Run 与后台执行

网页发 `POST /runs` 时正文来自请求体，用户身份来自 Bearer 校验。首轮可省略 `session_id`，服务器生成会话号与本轮运行号。

复用 `session.enqueue()`，统一提交 Run、用户消息、排队事件。新增 `deployment/trace.py`，在 `runs.py` 接入 `run.queued`、`run.started`、暂停确认与结束日志。

前端收到 202 后使用 `run_id` 订阅或查询，知识与票务工作由后台继续。一个会话已有未完成 Run 会返回 409，后台名额用尽返回 429。正常、空结果和运行期故障都可能发生于已返回 202 的本轮。

#### 复用 [SmartVoyage/services/session.py](../SmartVoyage/services/session.py)

~~~python
# 从上游调用进入 new_session，形参取自本段所述调用点。
def new_session(cur, uid, title):
    sid = str(uuid4())  # 生成独立会话号。
    cur.execute("INSERT INTO sv_sessions(id,user_id,title) VALUES(%s,%s,%s)", (sid, uid, title))  # 参数与 SQL 分开传入。
    return sid

# 从上游调用进入 enqueue，形参取自本段所述调用点。
def enqueue(uid, body):
    rid = str(uuid4())  # 每轮独立编号。
    # 在同一资源作用域执行下面的调用，离开作用域时自动收尾。
    with transaction() as cur:
        sid = str(body.session_id) if body.session_id else new_session(cur, uid, body.prompt[:50])  # 未指定会话时用问题前 50 个字符作标题。
        owned(cur, uid, sid, lock=True)  # 避免两个请求同时通过前置检查。
        cur.execute("SELECT id FROM sv_runs WHERE session_id=%s AND status IN ('queued','running') "
                    "LIMIT 1 FOR UPDATE", (sid,))
        if cur.fetchone():
            raise HTTPException(409, "本会话已有任务正在执行")  # 上一轮未结束时不追加新的问题。
        cur.execute("INSERT INTO sv_runs(id,session_id,status,agents) VALUES(%s,%s,'queued','[]')", (rid, sid))  # 先写父记录。
        cur.execute("INSERT INTO sv_messages(run_id,role,content) VALUES(%s,'user',%s)", (rid, body.prompt))  # 同一事务再写第一条消息。
        record(cur, rid, "status", status="queued")  # 和用户消息一起提交。
    return rid, sid  # 事务成功提交后才能返回编号。
~~~

#### 新增 [SmartVoyage/deployment/trace.py](../SmartVoyage/deployment/trace.py)

~~~python
"""生命期日志使用随机业务编号和固定事件名。"""

from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps
import re
from uuid import uuid4

from SmartVoyage.create_logger import logger

_ids = ContextVar("trace_ids", default={})
_FIELDS = ("session_id", "run_id", "task_id", "tool_request_id", "order_id", "payment_id")
_ID = re.compile(r"(?:task-)?[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", re.I)


# 从上游调用进入 _valid，形参取自本段所述调用点。
def _valid(values):
    return {key: str(values[key]) for key in _FIELDS if values.get(key) and _ID.fullmatch(str(values[key]))}


@contextmanager
# 从上游调用进入 span，形参取自本段所述调用点。
def span(**ids):
    # 合并上下文编号并保存恢复上一层所需的 token。
    token = _ids.set({**_ids.get(), **_valid(ids)})
    try:
        yield
    finally:
        # 离开业务代码时恢复进入之前的编号。
        _ids.reset(token)


# 从上游调用进入 event，形参取自本段所述调用点。
def event(name, **ids):
    logger.info(name, extra={"trace": {**_ids.get(), **_valid(ids)}})


# 从上游调用进入 traced_task，形参取自本段所述调用点。
def traced_task(function):
    @wraps(function)
    # 从上游调用进入 run，形参取自本段所述调用点。
    def run(self, task, *args, **kwargs):
        # 把本次执行的会话、Run 或 Task 编号放进独立上下文。
        with span(task_id=task.id):
            event("a2a.received")
            # 将计算出来的结果交回上游调用者。
            return function(self, task, *args, **kwargs)
    return run


# 从上游调用进入 tool_headers，形参取自本段所述调用点。
def tool_headers():
    # 与 MCP 服务收到的 HTTP 请求共享编号。
    ids = {**_ids.get(), "tool_request_id": str(uuid4())}
    event("mcp.dispatched", **ids)
    return {"X-SV-" + key.replace("_", "-"): value for key, value in ids.items()}


# 从上游调用进入 tool_received，形参取自本段所述调用点。
def tool_received(server):
    try:
        # 工具从 FastMCP 的执行上下文取得入站 HTTP 请求。
        request = server.get_context().request_context.request
    except ValueError:  # 单元测试可能直接调用工具函数。
        return
    if request is not None:
        ids = {key: request.headers.get("X-SV-" + key.replace("_", "-")) for key in _FIELDS}
        # 从收到的请求头恢复关联编号并记入日志。
        event("mcp.received", **ids)


# 从上游调用进入 traced_tool，形参取自本段所述调用点。
def traced_tool(server, function):
    @wraps(function)
    # 从上游调用进入 run，形参取自本段所述调用点。
    def run(*args, **kwargs):
        tool_received(server)
        # 将计算出来的结果交回上游调用者。
        return function(*args, **kwargs)
    return run
~~~

#### 修改 [SmartVoyage/api/routes/runs.py](../SmartVoyage/api/routes/runs.py)

~~~python
from SmartVoyage.knowledge.modes import DEFAULT_MODE, Mode
from threading import BoundedSemaphore, Thread
from SmartVoyage.workflow.graph import discard
from uuid import UUID
from pydantic import BaseModel, ConfigDict, StrictBool
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Response
from SmartVoyage.api.auth import identity, limit
from SmartVoyage.api.schemas import NewSession, Run, RunRequest
from SmartVoyage.services import chat, session, events
from SmartVoyage.orders import service as orders
from SmartVoyage.services.storage import transaction
from SmartVoyage.create_logger import logger
from SmartVoyage.deployment.trace import event, span

# 从上游调用进入 execute，形参取自本段所述调用点。
def execute(uid, sid, rid, prompt, resume=False, mode: Mode = DEFAULT_MODE, decision=None):
    # 把本次执行的会话、Run 或 Task 编号放进独立上下文。
    with span(session_id=sid, run_id=rid):
        # 将计算出来的结果交回上游调用者。
        return execute_run(uid, sid, rid, prompt, resume, mode, decision)

# 从上游调用进入 execute_run，形参取自本段所述调用点。
def execute_run(uid, sid, rid, prompt, resume, mode, decision):
    # 后台真正开始执行，通过 span 自动附上两个编号。
    event("run.started")
    thread_id = f"{uid}:{rid}"  # 每轮独立，身份和编号来自服务器。
    try:
        if not resume:
            session.transition(uid, sid, rid)  # 恢复时已经是 running。
        try:
            previous = "" if resume else chat.history(session.messages(uid, sid, recent=True))  # 从 MySQL 取最近三轮再拼接。
            # 调用主控图，返回 Answer；临时预览通过回调写入本轮事件。
            answer = chat.chat(prompt, previous, order_last=True, correct=False,
                               thread_id=thread_id, resume=resume, mode=mode, decision=decision,
                               preview=lambda i, text: events.preview(rid, i, text))  # 模型推理不持有数据库锁。
        except Exception as exc:
            logger.error("运行 %s 异常 %s", rid, type(exc).__name__)  # 不记录密码和用户问题。
            answer = chat.Answer("运行失败，请检查服务日志。", [], "failed")
        if answer.quote:
            # 持久化暂停事件后释放后台名额，保留 SQLite 检查点。
            with transaction() as cur:
                events.record(cur,rid,"quote",quote=answer.quote,text=answer.text,agents=answer.agents)
            event("run.awaiting_confirmation")
            return
        # 先保存 Run 终态和最终回答，再清对应检查点。
        session.transition(uid, sid, rid, answer)
        event("run.finished")  # 保存最终回答和状态。
        try:
            discard(thread_id)  # 终态事务提交后才清理图状态。
        except Exception as exc:
            logger.warning("运行 %s 检查点清理失败 %s", rid, type(exc).__name__)
    finally:
        slots.release()  # 即使数据库出错也释放并发名额。

# 从上游调用进入 recover_runs，形参取自本段所述调用点。
def recover_runs():
    for uid, sid, rid in session.recover():
        slots.acquire()  # 与新请求共用八个后台名额。
        try:
            Thread(target=execute, args=(uid, sid, rid, "", True)).start()
        except Exception:
            slots.release()
            raise

@router.post("/runs", response_model=Run, status_code=202)
# 从上游调用进入 create_run，形参取自本段所述调用点。
def create_run(body: RunRequest, background: BackgroundTasks, response: Response, uid: str = Depends(identity)):
    limit("run:" + uid, 10)  # 每位用户每个 60 秒窗口最多提交 10 次。
    if not slots.acquire(blocking=False):  # 无空位则立即拒绝，不阻塞请求线程。
        raise HTTPException(429, "后台繁忙")
    try:
        rid, sid = session.enqueue(uid, body)
        event("run.queued", run_id=rid, session_id=sid)  # 写入会话、运行与用户消息。
        background.add_task(execute, uid, sid, rid, body.prompt, mode=body.mode)  # 后台只携带身份编号，不传密码或令牌。
    except Exception:
        slots.release()  # 登记失败时后台无法释放，必须在这里释放。
        raise
    response.headers["Location"] = f"/runs/{rid}"  # 允许客户端直接使用查询地址。
    return Run(run_id=rid, session_id=sid, status="queued")  # 保存 session_id 用于下一轮，run_id 用于查询本轮。

@router.get("/runs/{rid}", response_model=Run)
# 从上游调用进入 get_run，形参取自本段所述调用点。
def get_run(rid: UUID, uid: str = Depends(identity)):
    return session.get_run(uid, str(rid))  # 即使知道编号也必须核验所有者。
~~~

<a id="e12-06"></a>

### E12.06　在 LangGraph 中创建并派发 A2A Task

后台调用 `chat.chat()`，图经 `plan` 获得意图与改写查询，`Nodes.query()` 负责票务、天气等只读专家分发。

修改 `services/chat.py` 的 `AGENT_URLS` 和 `send_batch()`。地址来自 Compose，任务由 `make_job()` 生成 `task_id`，派发事件把本轮 `run_id` 和任务号记录在一行。

只读网页请求走 `TaskClient.stream_query()`，专家返回 NDJSON，主控通过回调保存预览供网页 SSE 消费。客户端检查行和最终 Task 的编号。传输抛错时撤掉预览并由 `unpack()` 汇总；有说明的无匹配返回与空白成功回执分别处理。

#### 修改 [SmartVoyage/services/chat.py](../SmartVoyage/services/chat.py)

~~~~python
from SmartVoyage.knowledge.modes import DEFAULT_MODE, Mode
import asyncio  # 同一批查询并发执行。
import json  # 解析模型的路由结果。
import os
import re  # 去掉模型偶尔输出的 Markdown 围栏。
import uuid  # 给每个专家任务独立编号。
from dataclasses import dataclass  # 定义统一业务返回值。
from datetime import datetime  # 计算提示词中的今天。
from zoneinfo import ZoneInfo  # 明确使用上海日期。

from langchain_openai import ChatOpenAI  # 对接兼容 OpenAI 的网关。
from python_a2a import Message, MessageRole, Task, TaskState, TextContent  # 专家通信协议。
from SmartVoyage.config import Config  # 沿用 R01 配置。
from SmartVoyage.create_logger import logger
from SmartVoyage.deployment.trace import event  # 只记录状态，不记录用户正文。
from SmartVoyage.main_prompts import SmartVoyagePrompts as P  # 复用 R07 提示词。
from SmartVoyage.utils.transport import MODEL_OPTIONS, TaskClient, service_error  # 沿用超时及错误映射。

AGENT_URLS = {  # 专家名称与地址的唯一映射。
    "WeatherQueryAssistant": os.getenv("SV_WEATHER_A2A_URL", "http://127.0.0.1:5005"),  # 天气
    "TicketQueryAssistant": os.getenv("SV_TICKET_A2A_URL", "http://127.0.0.1:5006"),  # 票务
    "TicketOrderAssistant": os.getenv("SV_ORDER_A2A_URL", "http://127.0.0.1:5007"),  # 模拟订单
}

# 从上游调用进入 make_job，形参取自本段所述调用点。
def make_job(index, intent, query, previous):
    text = f"{previous}\nUser: {query}".strip()  # 专家也可以读到上下文。
    message = Message(content=TextContent(text=text), role=MessageRole.USER)  # 按 A2A 用户角色封装。
    task = Task(id="task-" + str(uuid.uuid4()), message=message.to_dict())  # 一次分发对应一个任务。
    return {"index": index, "intent": intent, "agent_name": conf.intent[intent],  # 通过配置把业务意图映射为专家名。
            "query_str": query, "task": task}  # 保留原始索引，供页面定位预览区域。

# 从上游调用进入 unpack，形参取自本段所述调用点。
def unpack(reply):
    if isinstance(reply, BaseException):  # gather 可将网络异常放回对应结果位置。
        info = service_error(reply)  # 只允许展示经过映射的错误。
        return "failed", f"{info['message']} ({info['code']})" if info else "专家请求未完成，请核对服务和任务结果。"  # 无法分类时使用通用提示。
    try:  # 兼容缺少部分字段的专家回复。
        if reply.status.state == TaskState.COMPLETED:  # 成功内容在产物中。
            text = reply.artifacts[0]["parts"][0]["text"]  # 取第一个产物中的第一段文字。
            if isinstance(text, str) and text.strip():  # 空文本不算可用的前置结果。
                return "completed", text  # 保留原文，避免再次调用模型。
            return "failed", "专家返回了空结果。"  # 不能用空回答判断订票条件。
        text = (reply.status.message or {}).get("content", {}).get("text") or "任务未完成。"  # 失败和追问读取状态。
        error = (reply.metadata or {}).get("error")  # 保留 R06 已公开的错误码。
        if error:  # 专家提供结构化错误时附上详情。
            text += "\n\n~~~json\n" + json.dumps(error, ensure_ascii=False, indent=2) + "\n~~~"  # 按 JSON 代码块展示，并保留中文。
        return ("input_required" if reply.status.state == TaskState.INPUT_REQUIRED else "failed"), text  # 区分等待用户补充和执行失败。
    except (AttributeError, TypeError, IndexError, KeyError):  # 格式异常也要阻断后续订票。
        return "failed", "专家响应格式不完整，无法确认结果。"  # 用稳定的提示代替 Python 堆栈。

# 从上游调用进入 send_batch，形参取自本段所述调用点。
async def send_batch(jobs, client_for, preview, correct=True):
    async def send(job):  # 每个任务对应一个协程。
        # 网络发送前记录本轮 Run 与这个专家 Task 的对应关系。
        event("a2a.dispatched", task_id=job["task"].id)
        client = client_for(job["agent_name"])  # 由入口决定是否缓存客户端。
        if preview is None or job["intent"] == "order":  # 订单只提交一次，等待最终回执。
            return await client.send_task_async(job["task"])  # 等待 A2A 返回完整 Task。
        index = job["index"]  # 绑定本协程自己的位置。
        try:  # 只有只读查询允许预览。
            reply = await client.stream_query(job["task"], lambda text: preview(index, text))  # R08 增量通道。
        except Exception:  # 流中断可能留下半句文字。
            preview(index, "")  # 撤下不完整的预览。
            raise  # 交给 gather 隔离本次失败。
        if correct:  # SSE 由 result 统一校正，不把完整 Task 当作生成片段。
            preview(index, unpack(reply)[1])  # 用最终结果校正最后一句。
        return reply  # 向汇总层返回完整任务。
    return await asyncio.gather(*(send(job) for job in jobs), return_exceptions=True)  # 按输入顺序收集。

# 从上游调用进入 chat，形参取自本段所述调用点。
def chat(prompt, previous="", *, llm=None, client_for=None, preview=None, planner=None, order_last=False, correct=True,
         thread_id=None, resume=False, mode: Mode = DEFAULT_MODE, decision=None):
    agents = []  # 每轮独立记录，不能放在模块全局。
    try:  # 统一处理意图识别与编排异常。
        if llm is None:  # 网页与命令行可传入已初始化模型。
            llm = create_model()  # HTTP 请求默认按需构建模型。
        if client_for is None:  # 允许使用入口自带的客户端缓存。
            client_for = lambda name: TaskClient(AGENT_URLS[name])  # HTTP 入口不共享会话客户端。
        from SmartVoyage.workflow.graph import Nodes, run  # 延迟导入，节点复用本模块的 A2A 函数。
        nodes = Nodes(llm, client_for, preview, planner, order_last, correct)
        inputs = {"prompt":prompt, "previous":previous, "mode":mode}
        if thread_id:
            inputs["owner"] = thread_id.split(":")[0]
        state = run(nodes, inputs, thread_id, resume, decision)
        if state.get("quote") and "order" not in state["results"]:
            from SmartVoyage.orders.quotes import describe
            # 将计算出来的结果交回上游调用者。
            return Answer(describe(state["quote"]), state.get("agents", []), "input_required", state["quote"])
        # 将计算出来的结果交回上游调用者。
        return Answer(state["text"], state.get("agents", []), state["status"])
    except json.JSONDecodeError:  # 意图模型返回了非 JSON 文本。
        return Answer("意图识别 JSON 解析失败，请重试。", agents, "failed")  # 解析失败时不创建专家任务。
    except Exception as exc:  # 接住其他配置或网络异常。
        logger.error("主控异常 %s", type(exc).__name__)  # 只记录异常类型。
        if resume:
            # 将计算出来的结果交回上游调用者。
            return Answer("上次运行中断，结果待核实，请勿重复提交订单。", [], "failed")
        info = service_error(exc)  # 统一处理模型和网络异常。
        text = f"{info['message']} ({info['code']})" if info else "处理失败，请检查模型配置、意图格式和专家服务。"  # 优先保留可公开的故障原因。
        return Answer(text, agents, "failed")  # 失败时仍返回统一的数据类型。
~~~~

#### 复用 [SmartVoyage/workflow/nodes.py](../SmartVoyage/workflow/nodes.py)

~~~python
    # 从上游调用进入 query，形参取自本段所述调用点。
    def query(self, s: State):
        jobs = [chat.make_job(n, i, s["queries"][i], s["previous"])
                for n, i in enumerate(s["intents"]) if i not in ("order", "attraction")]
        replies = asyncio.run(chat.send_batch(jobs, self.client_for, self.preview, self.correct))
        # 将计算出来的结果交回上游调用者。
        return dict(agents=[j["agent_name"] for j in jobs],
                    results={j["intent"]: chat.unpack(r) for j, r in zip(jobs, replies)})

    # 从上游调用进入 finish，形参取自本段所述调用点。
    def finish(self, s: State):
        ordered = [s["results"][i] for i in s["intents"]]  # 按用户意图顺序展示。
        states = {status for status, _ in ordered}
        status = "completed"
        if "failed" in states:
            status = "partial" if "completed" in states else "failed"
        elif "input_required" in states:
            status = "input_required"
        chat.logger.info("主控分发 %s 结果 %s", s["agents"], status)
        # 将计算出来的结果交回上游调用者。
        return dict(text="\n\n".join(text for _, text in ordered), status=status)
~~~

#### 复用 [SmartVoyage/utils/transport.py](../SmartVoyage/utils/transport.py)

~~~python
    # 从上游调用进入 stream_query，形参取自本段所述调用点。
    async def stream_query(self, task, preview):
        """只用于只读查询。中断时不自动重放，只有最终 Task 能作为前置结果。"""
        if self.is_order:
            raise ValueError("订票必须走单次提交路径")
        timeout = httpx.Timeout(self.task_timeout, connect=5)
        # 在同一资源作用域执行下面的调用，离开作用域时自动收尾。
        async with httpx.AsyncClient(timeout=timeout, trust_env=False, follow_redirects=False) as client:
            # 在同一资源作用域执行下面的调用，离开作用域时自动收尾。
            async with client.stream("POST", self.endpoint_url + "/smartvoyage/query-stream",
                                     headers=self.headers, json={"params": task.to_dict()}) as response:
                response.raise_for_status()
                async for line in response.aiter_lines():
                    event = json.loads(line)
                    if event["id"] != task.id:
                        raise ValueError("流式任务 ID 不匹配")
                    if "preview" in event:
                        preview(event["preview"])
                    elif "result" in event:
                        result = Task.from_dict(event["result"])
                        if result.id != task.id:
                            raise ValueError("最终任务 ID 不匹配")
                        return result
        raise requests.ConnectionError("查询流缺少最终任务")
~~~

<a id="e12-07"></a>

### E12.07　进入票务 A2A、MCP 和数据库，返回三种结果

票务 A2A 的流式路由还原同一个 Task，`@traced_task` 将 `task_id` 放进专家进程的执行上下文。`tool_headers()` 为 MCP 会话新建 `tool_request_id`；MCP 包装器在工具调用时读取同一报头。模型 ToolCall 的 `tool_call_id` 负责配对一条工具调用和回复。

票务工具在 MySQL 使用只读账号查询 CA1521。正常返回数据，查询成功无行返回 `no_data`，数据库连接失败返回明确的 `DATABASE_UNAVAILABLE`。最后由 A2A Task、主控与 SSE 或 Run 查询返回网页。

天气、模拟订单专家接入相同追踪方式。知识经 `knowledge/client.py` 直接调用知识 MCP；`knowledge/index.py` 在独立建库任务中写 Milvus 和共享索引指针。

#### 复用 [SmartVoyage/utils/streaming.py](../SmartVoyage/utils/streaming.py)

~~~python
# 从上游调用进入 query_app，形参取自本段所述调用点。
def query_app(agent):
    # 保留 SDK 原有路由，NDJSON 是本项目给网页使用的查询扩展。
    app = create_flask_app(agent)

    @app.post("/smartvoyage/query-stream")
    # 从上游调用进入 stream_query，形参取自本段所述调用点。
    def stream_query():
        task = Task.from_dict(request.get_json()["params"])
        events = Queue()

        # 从上游调用进入 execute，形参取自本段所述调用点。
        def execute():
            try:
                result = agent.handle_task(task, preview=lambda text: events.put({"preview": text}))
                events.put({"result": result.to_dict()})
            finally:
                events.put(None)

        # 从上游调用进入 lines，形参取自本段所述调用点。
        def lines():
            Thread(target=execute, daemon=True).start()
            while (event := events.get()) is not None:
                yield json.dumps({"id": task.id, **event}, ensure_ascii=False) + "\n"

        # 将计算出来的结果交回上游调用者。
        return Response(lines(), mimetype="application/x-ndjson",
                        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})

    return app
~~~

#### 修改 [SmartVoyage/a2a_server/ticket_server.py](../SmartVoyage/a2a_server/ticket_server.py)

~~~python
import asyncio
import json
from datetime import datetime

import pytz
from langchain_core.messages import ToolMessage
from langchain_core.prompts import ChatPromptTemplate
from langchain_mcp_adapters.tools import load_mcp_tools
from langchain_openai import ChatOpenAI
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client
from python_a2a import A2AServer, AgentCard, AgentSkill, TaskState, TaskStatus

import os
from SmartVoyage.config import Config
from SmartVoyage.deployment.trace import tool_headers, traced_task
from SmartVoyage.query_data.ticket_schema import TICKET_COLUMNS_TEXT as table_schema_string
from SmartVoyage.utils.streaming import FINAL_STYLE, model_turn, query_app
from SmartVoyage.utils.transport import MODEL_OPTIONS, service_error
from SmartVoyage.create_logger import logger
from SmartVoyage.utils.errors import failure, publish_error
from SmartVoyage.utils.format import DateEncoder

# 容器通过服务名找到 MCP，本机旧入口回退到原本机端口。
MCP_URL = os.getenv("SV_TICKET_MCP_URL", "http://127.0.0.1:8001/mcp")

agent_card = AgentCard(
    name="TicketQueryAssistant", description="查询机票、演唱会和火车票",
    url=os.getenv("SV_TICKET_A2A_URL", "http://127.0.0.1:5006"), version="1.1.0",
    capabilities={"streaming": False, "memory": False},
    skills=[
        AgentSkill(name="query_tickets", description="查本地票务，完整火车区间转实时",
                   examples=["查航班 CA1521", "西安 2026-02-04 覃宜杨演唱会"]),
        AgentSkill(name="query_realtime_tickets", description="按站名、日期和席别查实时列车",
                   examples=["明天北京南到上海虹桥二等座"]),
    ],
)

# 从上游调用进入 invoke_tool，形参取自本段所述调用点。
async def invoke_tool(call, tool_map):
    """执行一条 ToolCall，即使失败也按原 id 返回一条 ToolMessage，供下一轮纠正。"""
    name = call["name"]
    try:
        if name not in tool_map:
            raise ValueError("工具未授权")
        # 传完整调用对象给 LangChain，适配器负责通过 MCP 会话发出请求。
        result = await tool_map[name].ainvoke(call)
        if result.status == "error" or result.tool_call_id != call["id"]:
            raise ValueError("MCP 执行失败或返回的调用编号不匹配")
        payload = json.loads(result.text)
        if payload["status"] not in ("success", "no_data", "error"):
            raise ValueError("未知票务状态")
        if payload["status"] == "success":
            rows = payload.get("data")
            if not isinstance(rows, list) or not rows:
                raise ValueError("成功响应缺少票务记录")
            # 提前校验三种票务必需的展示字段，避免在生成最终产物时才发现异常。
            for row in rows:
                format_ticket(row, payload.get("source", "来源未标明"))
    except Exception as exc:
        logger.warning("票务工具 %s 调用异常 %s", name, type(exc).__name__)
        payload = failure("MCP_TOOL_ERROR", "工具或返回数据无效，请核对工具和参数。", "ticket_mcp", correctable=True)

    # no_data 也是一次正常完成的查询，模型可以据此选择备用席别。
    message = ToolMessage(
        name=name, tool_call_id=call["id"],
        content=json.dumps(payload, cls=DateEncoder, ensure_ascii=False),
        status="error" if payload["status"] == "error" else "success",
    )
    # 将计算出来的结果交回上游调用者。
    return message, payload

# 从上游调用进入 finish_ticket_query，形参取自本段所述调用点。
def finish_ticket_query(text, last_batch, details):
    """以最后一批判断是否仍有调用失败，保留各轮成功查到的票务明细。"""
    if not last_batch:
        # 将计算出来的结果交回上游调用者。
        return TaskState.INPUT_REQUIRED, text or "请补充票务类型和查询条件。"

    # 上一轮错误若已在后续轮次纠正，就不会一直阻止任务完成。
    for item in last_batch:
        if item["status"] == "error":
            # 将计算出来的结果交回上游调用者。
            return TaskState.FAILED, item.get("message") or "票务查询失败。"
    # 查询最终没有原始明细时，归入没有匹配结果的分支。
    if not details:
        item = last_batch[0]
        source = item.get("source", "来源未标明")
        reason = item.get("message") or "没有匹配的票务记录。"
        # 将计算出来的结果交回上游调用者。
        return TaskState.INPUT_REQUIRED, f"{reason}（{source}）"
    if not text:
        # 将计算出来的结果交回上游调用者。
        return TaskState.FAILED, "模型未返回票务说明。"

    # 模型负责比较、解释，票价、余票、来源等明细由程序直接从原始记录生成。
    return TaskState.COMPLETED, text + "\n\n**票务明细**\n- " + "\n- ".join(details)

# 从上游调用进入 run_ticket_agent，形参取自本段所述调用点。
async def run_ticket_agent(model, tools, conversation, ticket_rows=None, error=None, preview=None):
    # 只绑定 AgentCard 声明且 MCP 实际提供的工具。
    allowed = {skill.name for skill in agent_card.skills}
    tool_map = {tool.name: tool for tool in tools if tool.name in allowed}
    if not tool_map:
        # 将计算出来的结果交回上游调用者。
        return TaskState.FAILED, "未发现票务工具。"
    bound = model.bind_tools(list(tool_map.values()), tool_choice="auto")
    messages = ticket_prompt.format_messages(
        today=datetime.now(pytz.timezone("Asia/Shanghai")).date().isoformat(),
        conversation=conversation,
    )
    seen = set()       # 同一任务内不能复用调用编号。
    last_batch = []    # 最近一轮的业务结果，用于判断最终状态。
    details = []       # 保存各轮成功的原始票务明细。

    for turn in range(MAX_ROUNDS + 1):
        # 每次携带完整消息历史。最后一轮仅允许模型总结，不再执行工具。
        # 只在已有成功查询证据后展示正文。纠参、追问、失败不暴露工具参数。
        show = preview if last_batch and all(item["status"] == "success" for item in last_batch) else None
        answer = await asyncio.to_thread(model_turn, bound, list(messages), show)
        if answer.invalid_tool_calls:
            # 将计算出来的结果交回上游调用者。
            return TaskState.FAILED, "工具参数无法解析。"
        calls = answer.tool_calls
        if not calls:
            # 将计算出来的结果交回上游调用者。
            return finish_ticket_query(answer.text.strip(), last_batch, details)

        if turn == MAX_ROUNDS or len(seen) + len(calls) > MAX_CALLS:
            # 将计算出来的结果交回上游调用者。
            return TaskState.FAILED, "票务工具调用次数超过限制。"
        # 整批检查通过才开始执行，避免处理了一半才发现重复编号。
        ids = [call.get("id") for call in calls]
        if not all(ids) or len(set(ids)) != len(ids) or seen.intersection(ids):
            # 将计算出来的结果交回上游调用者。
            return TaskState.FAILED, "工具调用标识缺失或重复。"
        seen.update(ids)

        # 一条 AIMessage 可提出多条调用，每条都要有对应的工具回复。
        messages.append(answer)
        last_batch = []
        if error is not None:
            error.clear()  # 模型已提出新一批调用，旧错误不应污染后续成功。
        for call in calls:
            message, payload = await invoke_tool(call, tool_map)
            messages.append(message)
            last_batch.append(payload)
            if payload["status"] == "error":
                if error is not None and not error:
                    error.update(payload)
                # 基础设施故障无法靠改写 SQL 修复，直接返回原始业务错误。
                if payload.get("correctable") is False:
                    if error is not None:
                        error.clear()
                        error.update(payload)
                    # 将计算出来的结果交回上游调用者。
                    return TaskState.FAILED, payload["message"]
            source = payload.get("source", "来源未标明")
            logger.info("票务第 %s 轮 %s 返回 %s，来源 %s",
                        turn + 1, call["name"], payload["status"], source)
            if payload["status"] == "success":
                # R06 只传递工具返回的原始记录，避免下一位智能体解析自然语言。
                if ticket_rows is not None:
                    ticket_rows.extend(dict(row, source=source) for row in payload["data"])
                details.extend(format_ticket(row, source) for row in payload["data"])

# 从上游调用进入 get_ticket_info，形参取自本段所述调用点。
async def get_ticket_info(model, conversation, ticket_rows=None, error=None, preview=None):
    # 连接 MCP，会话关联编号随请求头传入。
    async with streamablehttp_client(MCP_URL, headers=tool_headers()) as (read, write, _):
        # 在同一资源作用域执行下面的调用，离开作用域时自动收尾。
        async with ClientSession(read, write) as session:
            await session.initialize()
            # 工具发现和所有轮次共用当前会话，循环结束后再释放连接。
            tools = await load_mcp_tools(session)
            logger.info("票务 MCP 发现工具 %s", [tool.name for tool in tools])
            return await run_ticket_agent(model, tools, conversation, ticket_rows, error, preview)

class TicketQueryServer(A2AServer):
    # 从上游调用进入 __init__，形参取自本段所述调用点。
    def __init__(self, model=None):
        super().__init__(agent_card=agent_card)
        conf = Config()
        self.llm = model or ChatOpenAI(
            model=conf.model_name, base_url=conf.base_url, api_key=conf.api_key,
            temperature=0.1, **MODEL_OPTIONS,
        )

    @traced_task
    # 从上游调用进入 handle_task，形参取自本段所述调用点。
    def handle_task(self, task, preview=None):
        ticket_rows = []  # 每个任务独立保存，不能使用实例级共享列表。
        error = {}  # 每个请求独立保存，任务复用时清除过期状态。
        task.metadata.pop("error", None)
        task.metadata.pop("ticket_rows", None)
        content = (task.message or {}).get("content", {})
        query = content.get("text") if isinstance(content, dict) else None
        try:
            if not isinstance(query, str) or not query.strip():
                state, text = TaskState.INPUT_REQUIRED, "请提供票务问题。"
            else:
                state, text = asyncio.run(get_ticket_info(self.llm, query, ticket_rows, error, preview))
        except Exception as exc:
            logger.error("票务调用异常 %s", type(exc).__name__)
            state, text = TaskState.FAILED, "请检查模型和票务 MCP 服务。"
            info = service_error(exc)
            if info:
                error.clear()
                error.update(info)
                text = info["message"]

        # 成功产物与追问、失败消息使用不同的 A2A 字段。
        logger.info("票务任务结束，状态 %s", state)
        task.artifacts = []
        if state == TaskState.COMPLETED:
            task.metadata["ticket_rows"] = ticket_rows
            task.artifacts = [{"parts": [{"type": "text", "text": text}]}]
            task.status = TaskStatus(state=state)
        else:
            task.status = TaskStatus(state=state, message={"role": "agent", "content": {"text": text}})
        if state == TaskState.FAILED:
            publish_error(task, error, text, "ticket_agent")
        return task

if __name__ == "__main__":
    server = TicketQueryServer()
    print("票务服务", agent_card.name, agent_card.url, agent_card.description)
    for skill in agent_card.skills:
        print(skill.name, skill.description)
    query_app(server).run(host=os.getenv("SV_BIND_HOST", "127.0.0.1"), port=5006)
~~~

#### 修改 [SmartVoyage/mcp_server/mcp_ticket_server.py](../SmartVoyage/mcp_server/mcp_ticket_server.py)

~~~python
import os
from SmartVoyage.deployment.trace import traced_tool

import json
import hashlib
from redis.exceptions import RedisError
from SmartVoyage.services.storage import cache
import re
from datetime import date

from mcp.server.fastmcp import FastMCP

from SmartVoyage.create_logger import logger
from SmartVoyage.utils.errors import failure
from SmartVoyage.query_data.query1 import TicketService
from SmartVoyage.utils.format import DateEncoder

from SmartVoyage.query_data.ticket_schema import ROUTE_COLUMNS, TICKETS_BY_TABLE

# 从上游调用进入 local_query，形参取自本段所述调用点。
def local_query(statement, params):
    payload = json.loads(service.execute_query(statement, params))
    payload.setdefault("source", "本地MySQL样例")  # 保留数据库报告的故障来源。
    # 将计算出来的结果交回上游调用者。
    return json.dumps(payload, cls=DateEncoder, ensure_ascii=False)

# 从上游调用进入 query_tickets，形参取自本段所述调用点。
def query_tickets(sql: str) -> str:
    try:
        table, filters, statement, params = build_query(sql)
        train = _extract_train_query_params(table, filters)
        if train:
            logger.info("按区间和日期转实时查询")
            # 将计算出来的结果交回上游调用者。
            return query_realtime_tickets(**train)
        logger.info("本地查询 %s", table)
        # 将计算出来的结果交回上游调用者。
        return local_query(statement, params)
    except ValueError as exc:
        # 将计算出来的结果交回上游调用者。
        return json.dumps(failure("INVALID_QUERY_PARAMETER", str(exc), "ticket_mcp", correctable=True), ensure_ascii=False, cls=DateEncoder)

# 从上游调用进入 create_ticket_mcp_server，形参取自本段所述调用点。
def create_ticket_mcp_server():
    server = FastMCP(name="TicketTools", instructions="只读票务查询",
                     stateless_http=True, json_response=True, host=os.getenv("SV_BIND_HOST", "127.0.0.1"), port=8001, log_level="ERROR")
    server.tool(name="query_tickets", description="输入单表 SELECT，查本地机票、演出、车次样例。完整火车区间和日期转实时。")(traced_tool(server, query_tickets))
    server.tool(name="query_realtime_tickets", description="查实时火车票。明确站名、YYYY-MM-DD、可选席别。")(traced_tool(server, query_realtime_tickets))
    logger.info("%s %s http://127.0.0.1:8001/mcp", server.name, server.instructions)
    return server

if __name__ == "__main__":
    create_ticket_mcp_server().run(transport="streamable-http")
~~~

#### 复用 [SmartVoyage/query_data/query1.py](../SmartVoyage/query_data/query1.py)

~~~python
class TicketService:
    # 从上游调用进入 __init__，形参取自本段所述调用点。
    def __init__(self):
        # 保存配置；查询时再建立连接，方便捕获连接失败。
        self.conf = Config()

    # 从上游调用进入 execute_query，形参取自本段所述调用点。
    def execute_query(self, sql: str, params=()) -> str:
        try:
            # 每次调用独占一个连接，退出 with 块后自动关闭。
            with mysql.connector.connect(
                # 本机使用已验证可连接的纯 Python 驱动路径。
                use_pure=True,
                host=self.conf.host,
                port=self.conf.port,
                user="sv_query",
                password=os.getenv("SV_READER_PASSWORD", ""),
                database=self.conf.database,
                connection_timeout=5,
            ) as conn:
                # 本节只读演示数据。查询值与 SQL 模板分别传入。
                conn.start_transaction(readonly=True)
                # 在同一资源作用域执行下面的调用，离开作用域时自动收尾。
                with conn.cursor(dictionary=True) as cursor:
                    # 向 MySQL 分别传入语句模板和固定参数。
                    cursor.execute(sql, params)
                    rows = cursor.fetchall()

            # 空列表代表查询成功但没有匹配的票。
            if rows:
                result = {"status": "success", "data": rows}
            else:
                result = {"status": "no_data", "message": "未找到票务数据，请确认查询条件。"}
            # 将计算出来的结果交回上游调用者。
            return json.dumps(result, cls=DateEncoder, ensure_ascii=False)
        except mysql.connector.Error as exc:
            # 日志记录错误编号，调用方得到稳定的错误结构。
            logger.error("票务查询失败，MySQL 错误码 %s", exc.errno)
            # 将计算出来的结果交回上游调用者。
            return json.dumps(database_error(exc.errno), cls=DateEncoder, ensure_ascii=False)
~~~

#### 修改 [SmartVoyage/a2a_server/weather_server.py](../SmartVoyage/a2a_server/weather_server.py)

~~~python
import asyncio
import json
from datetime import datetime

import pytz
from langchain_core.messages import ToolMessage
from langchain_core.prompts import ChatPromptTemplate
from langchain_mcp_adapters.tools import load_mcp_tools
from langchain_openai import ChatOpenAI
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client
from python_a2a import A2AServer, AgentCard, AgentSkill, TaskStatus, TaskState

import os
from SmartVoyage.config import Config
from SmartVoyage.deployment.trace import tool_headers, traced_task
from SmartVoyage.utils.streaming import FINAL_STYLE, model_turn, query_app
from SmartVoyage.utils.transport import MODEL_OPTIONS, service_error
from SmartVoyage.create_logger import logger
from SmartVoyage.utils.errors import failure, publish_error
from SmartVoyage.utils.format import DateEncoder

# 容器通过服务名找到 MCP，本机旧入口回退到原本机端口。
MCP_URL = os.getenv("SV_WEATHER_MCP_URL", "http://127.0.0.1:8002/mcp")

agent_card = AgentCard(
    name="WeatherQueryAssistant",
    description="查询天气预报和数据库中可查询的日期",
    url=os.getenv("SV_WEATHER_A2A_URL", "http://127.0.0.1:5005"),
    version="1.1.0",
    capabilities={"streaming": False, "memory": False},
    skills=[
        AgentSkill(name="query_weather", description="查询单日或一段时间的天气",
                   examples=["北京明天天气怎么样？", "上海未来三天的天气"]),
        AgentSkill(name="list_weather_dates", description="列出某城市已有预报的日期",
                   examples=["西安有哪些日期可查？"]),
    ],
)

# 从上游调用进入 get_weather，形参取自本段所述调用点。
async def get_weather(model, conversation, error=None, preview=None):
    # 同一个 MCP 会话贯穿工具发现、执行和可能的后续工具调用。
    async with streamablehttp_client(MCP_URL, headers=tool_headers()) as (read, write, _):
        # 在同一资源作用域执行下面的调用，离开作用域时自动收尾。
        async with ClientSession(read, write) as session:
            await session.initialize()
            # 发现真实工具，再交给专家的工具选择循环。
            tools = await load_mcp_tools(session)
            return await run_weather_agent(model, tools, conversation, error, preview)

class WeatherQueryServer(A2AServer):
    # 从上游调用进入 __init__，形参取自本段所述调用点。
    def __init__(self):
        super().__init__(agent_card=agent_card)
        conf = Config()
        self.llm = ChatOpenAI(
            model=conf.model_name, base_url=conf.base_url, api_key=conf.api_key,
            temperature=conf.temperature, **MODEL_OPTIONS,
        )

    @traced_task
    # 从上游调用进入 handle_task，形参取自本段所述调用点。
    def handle_task(self, task, preview=None):
        error = {}  # 每个请求独立保存，任务复用时清除过期状态。
        task.metadata.pop("error", None)
        content = (task.message or {}).get("content", {})
        query = content.get("text") if isinstance(content, dict) else None
        try:
            if not isinstance(query, str) or not query.strip():
                state, text = TaskState.INPUT_REQUIRED, "请提供天气查询问题。"
            else:
                state, text = asyncio.run(get_weather(self.llm, query, error, preview))
        except Exception as exc:
            logger.error("模型或 MCP 通信失败 %s", type(exc).__name__)
            state, text = TaskState.FAILED, "天气服务暂时不可用，请检查模型和 MCP 连接。"
            info = service_error(exc)
            if info:
                error.clear()
                error.update(info)
                text = info["message"]

        # 与原有 A2A 客户端约定一致：成功取 artifacts，其他状态取 message。
        if state == TaskState.COMPLETED:
            task.artifacts = [{"parts": [{"type": "text", "text": text}]}]
            task.status = TaskStatus(state=state)
        else:
            task.artifacts = []
            task.status = TaskStatus(state=state, message={"role": "agent", "content": {"text": text}})
        if state == TaskState.FAILED:
            publish_error(task, error, text, "weather_agent")
        return task

if __name__ == "__main__":
    weather_server = WeatherQueryServer()
    print("名称:", agent_card.name)
    print("描述:", agent_card.description)
    for skill in agent_card.skills:
        print(f"- {skill.name}: {skill.description}")
    query_app(weather_server).run(host=os.getenv("SV_BIND_HOST", "127.0.0.1"), port=5005)
~~~

#### 修改 [SmartVoyage/a2a_server/order_server.py](../SmartVoyage/a2a_server/order_server.py)

~~~python
import asyncio
import json
import uuid
from concurrent.futures import Future
from threading import Lock
from copy import deepcopy
from datetime import datetime

import pytz
from langchain_classic.agents import AgentExecutor, create_tool_calling_agent
from langchain_core.agents import AgentFinish
from langchain_core.prompts import ChatPromptTemplate
from langchain_core.runnables import RunnableLambda
from langchain_mcp_adapters.tools import load_mcp_tools
from langchain_openai import ChatOpenAI
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client
from python_a2a import (
    A2AServer, AgentCard, AgentSkill, Message, MessageRole,
    Task, TaskState, TaskStatus, TextContent, run_server,
)

import os
from SmartVoyage.config import Config
from SmartVoyage.deployment.trace import tool_headers, traced_task
from SmartVoyage.utils.transport import MODEL_OPTIONS, service_error, TaskClient
from SmartVoyage.create_logger import logger
from SmartVoyage.utils.errors import publish_error
from SmartVoyage.utils.format import DateEncoder

# 容器通过服务名找到 MCP，本机旧入口回退到原本机端口。
MCP_URL = os.getenv("SV_ORDER_MCP_URL", "http://127.0.0.1:8003/mcp")
# 模拟订单专家由此找到票务专家。
TICKET_URL = os.getenv("SV_TICKET_A2A_URL", "http://127.0.0.1:5006")
agent_card = AgentCard(
    name="TicketOrderAssistant", description="查余票后模拟订票，不出票、不支付",
    url=os.getenv("SV_ORDER_A2A_URL", "http://127.0.0.1:5007"), version="1.1.0",
    capabilities={"streaming": False, "memory": False},
    skills=[
        AgentSkill(name="order_train", description="模拟预订火车票",
                   examples=["模拟预订明天北京南到上海虹桥 G13 二等座 1 张"]),
        AgentSkill(name="order_flight", description="模拟预订飞机票",
                   examples=["模拟预订 2026-02-04 CA1521 商务舱 2 张"]),
        AgentSkill(name="order_concert", description="模拟预订演唱会门票",
                   examples=["模拟预订 2026-02-04 西安覃宜杨演唱会普通票 1 张"]),
    ],
)

# 从上游调用进入 run_order_agent，形参取自本段所述调用点。
async def run_order_agent(model, tools, query, rows):
    allowed = {skill.name for skill in agent_card.skills}
    tools = [tool for tool in tools if tool.name in allowed]
    if not tools:
        raise RuntimeError("订票 MCP 未提供已声明的工具")
    agent = create_tool_calling_agent(model, tools, prompt)
    submitted = False

    # 从上游调用进入 guard，形参取自本段所述调用点。
    def guard(plan):
        # 输出解析器将模型回复转为 AgentFinish 或一组 AgentAction。
        nonlocal submitted
        if isinstance(plan, AgentFinish):
            return plan
        if submitted:
            # 第二轮只允许总结，拦住重复的模拟操作。
            return AgentFinish(return_values={"output": ""}, log="已执行模拟工具")
        if len(plan) != 1 or plan[0].tool not in allowed:
            raise NeedInput("请一次明确一项模拟预订。")
        check_order(plan[0], rows)
        submitted = True
        return plan

    # 在真正执行工具之前校验模型计划。每个任务独立创建执行器。
    executor = AgentExecutor(
        agent=agent | RunnableLambda(guard), tools=tools,
        max_iterations=2, return_intermediate_steps=True, verbose=False,
    )
    # 在 MCP 上下文退出前处理业务追问，避免被异步任务组包装成异常组。
    try:
        response = await executor.ainvoke({
            "input": query, "rows": json.dumps(rows, cls=DateEncoder, ensure_ascii=False),
            "today": datetime.now(pytz.timezone("Asia/Shanghai")).date().isoformat(),
        })
    except NeedInput as exc:
        # 将计算出来的结果交回上游调用者。
        return TaskState.INPUT_REQUIRED, str(exc)
    steps = response["intermediate_steps"]
    if not steps:
        # 将计算出来的结果交回上游调用者。
        return TaskState.INPUT_REQUIRED, "未执行模拟预订。" + response["output"]
    action, observation = steps[0]
    # MCP 适配器可能返回文本块列表，提取实际工具回执。
    if isinstance(observation, list):
        observation = "".join(part.get("text", "") for part in observation if isinstance(part, dict))
    if not isinstance(observation, str) or not observation.startswith("【模拟】"):
        raise RuntimeError("未获得有效的模拟回执")
    logger.info("模拟订票工具执行完成 %s", action.tool)
    # 将计算出来的结果交回上游调用者。
    return TaskState.COMPLETED, observation

# 从上游调用进入 order_tickets，形参取自本段所述调用点。
async def order_tickets(model, query, rows):
    # 连接 MCP，会话关联编号随请求头传入。
    async with streamablehttp_client(MCP_URL, headers=tool_headers()) as (read, write, _):
        # 在同一资源作用域执行下面的调用，离开作用域时自动收尾。
        async with ClientSession(read, write) as session:
            await session.initialize()
            # 发现真实工具，再交给专家的工具选择循环。
            tools = await load_mcp_tools(session)
            return await run_order_agent(model, tools, query, rows)

    @traced_task
    # 从上游调用进入 _execute，形参取自本段所述调用点。
    def _execute(self, task):
        task.metadata.pop("error", None)
        error = {}
        content = (task.message or {}).get("content", {})
        query = content.get("text") if isinstance(content, dict) else None
        try:
            state, text = asyncio.run(self.process(query.strip() if isinstance(query, str) else "", error))
        except NeedInput as exc:
            state, text = TaskState.INPUT_REQUIRED, str(exc)
        except Exception as exc:
            logger.error("模拟订票异常 %s", type(exc).__name__)
            state, text = TaskState.FAILED, "模拟订票失败，请检查票务助手、模型和订票 MCP。"
            info = service_error(exc)
            if info:
                error.clear()
                error.update(info)
                text = info["message"]
        task.artifacts = []
        if state == TaskState.COMPLETED:
            task.artifacts = [{"parts": [{"type": "text", "text": text}]}]
            task.status = TaskStatus(state=state)
        else:
            task.status = TaskStatus(state=state, message={"role": "agent", "content": {"text": text}})
        if state == TaskState.FAILED:
            publish_error(task, error, text, "order_agent")
        return task

if __name__ == "__main__":
    server = TicketOrderServer()
    print(agent_card.name, agent_card.description, agent_card.url)
    for skill in agent_card.skills:
        print(skill.name, skill.description)
    run_server(server, host=os.getenv("SV_BIND_HOST", "127.0.0.1"), port=5007)
~~~

#### 修改 [SmartVoyage/mcp_server/mcp_weather_server.py](../SmartVoyage/mcp_server/mcp_weather_server.py)

~~~python
import mysql.connector
import json
import os
from SmartVoyage.deployment.trace import tool_received
import re
from datetime import date

from mcp.server.fastmcp import FastMCP

from SmartVoyage.config import Config
from SmartVoyage.create_logger import logger
from SmartVoyage.utils.errors import database_error, failure
from SmartVoyage.utils.format import DateEncoder

def create_weather_mcp_server():
    # 创建FastMCP实例
    weather_mcp = FastMCP(name="WeatherTools",
                         instructions="天气查询工具，基于 weather_data 表。",
                         log_level="ERROR",
                         stateless_http=True, json_response=True, host=os.getenv("SV_BIND_HOST", "127.0.0.1"), port=8002)

    # 实例化天气服务对象
    service = WeatherService()

    @weather_mcp.tool(
        name="query_weather",
        description=(
            "查指定城市某日或连续最多30天的天气。sql 必须使用以下格式，替换城市和日期："
            f"SELECT {service.fields} FROM weather_data WHERE city = '西安' AND fx_date = '2026-12-22'。"
            "范围查询把最后的等号和日期改为 BETWEEN '2026-12-22' AND '2026-12-24' ORDER BY fx_date。"
            "只传纯 SQL，示例日期不代表今天。"
        ),
    )
    # 从上游调用进入 query_weather，形参取自本段所述调用点。
    def query_weather(sql: str) -> str:
        tool_received(weather_mcp)
        logger.info("收到 query_weather 请求")
        # 将计算出来的结果交回上游调用者。
        return service.execute_query(sql)

    @weather_mcp.tool(
        name="list_weather_dates",
        description="查询某城市最近的最多30个有记录的日期，可包含历史日期。只需城市，不返回天气详情。",
    )
    # 从上游调用进入 list_weather_dates，形参取自本段所述调用点。
    def list_weather_dates(city: str) -> str:
        tool_received(weather_mcp)
        logger.info("收到 list_weather_dates 请求")
        # 将计算出来的结果交回上游调用者。
        return service.available_dates(city)

    # 打印服务器信息
    logger.info("=== 天气MCP服务器信息 ===")
    logger.info(f"名称: {weather_mcp.name}")
    logger.info(f"描述: {weather_mcp.instructions}")

    # 运行服务器
    try:
        print("服务器已启动，请访问 http://127.0.0.1:8002/mcp")
        weather_mcp.run(transport="streamable-http")  # 使用 streamable-http 传输方式
    except Exception as e:
        print(f"服务器启动失败: {e}")

if __name__ == '__main__':
    create_weather_mcp_server()
~~~

#### 修改 [SmartVoyage/mcp_server/mcp_order_server.py](../SmartVoyage/mcp_server/mcp_order_server.py)

~~~python
import os
from SmartVoyage.deployment.trace import tool_received
"""R06 纯模拟工具。无购票接口、支付、订单写入或库存变更。"""
from datetime import date

from mcp.server.fastmcp import FastMCP

from SmartVoyage.create_logger import logger


order_mcp = FastMCP(
    name="OrderTools", instructions="仅模拟订票，不实际出票或扣款。",
    stateless_http=True, json_response=True, host=os.getenv("SV_BIND_HOST", "127.0.0.1"), port=8003, log_level="ERROR",
)


# 从上游调用进入 simulate，形参取自本段所述调用点。
def simulate(kind, day, item, seat, number):
    # 三个工具共享日期、票种信息和张数校验。
    if date.fromisoformat(day).isoformat() != day:
        raise ValueError("请使用 YYYY-MM-DD 日期")
    if not item.strip() or not seat.strip() or number <= 0:
        raise ValueError("请提供有效票务信息和正整数张数")
    result = f"【模拟】{kind}预订成功：{day} {item} {seat} {number}张。未实际出票、扣款或扣减库存。"
    logger.info("模拟订单工具返回")
    return result


@order_mcp.tool(name="order_train", description="模拟预订火车票，需出发日期、车次、席别和张数。")
# 从上游调用进入 order_train，形参取自本段所述调用点。
def order_train(departure_date: str, train_number: str, seat_type: str, number: int) -> str:
    tool_received(order_mcp)
    # 将计算出来的结果交回上游调用者。
    return simulate("火车票", departure_date, train_number, seat_type, number)


@order_mcp.tool(name="order_flight", description="模拟预订飞机票，seat_type 填舱位。")
# 从上游调用进入 order_flight，形参取自本段所述调用点。
def order_flight(departure_date: str, flight_number: str, seat_type: str, number: int) -> str:
    tool_received(order_mcp)
    # 将计算出来的结果交回上游调用者。
    return simulate("飞机票", departure_date, flight_number, seat_type, number)


@order_mcp.tool(name="order_concert", description="模拟预订演出票，需演出日期、艺人、场馆、票档和张数。")
# 从上游调用进入 order_concert，形参取自本段所述调用点。
def order_concert(start_date: str, artist: str, venue: str, seat_type: str, number: int) -> str:
    tool_received(order_mcp)
    # 上游 aritist 拼写与 R05 的 artist 不一致，这里统一为 artist。
    if not artist.strip() or not venue.strip():
        raise ValueError("缺少艺人或场馆")
    # 将计算出来的结果交回上游调用者。
    return simulate("演出票", start_date, f"{artist} {venue}", seat_type, number)


# 从上游调用进入 create_order_mcp_server，形参取自本段所述调用点。
def create_order_mcp_server():
    logger.info("%s %s http://127.0.0.1:8003/mcp", order_mcp.name, order_mcp.instructions)
    order_mcp.run(transport="streamable-http")


if __name__ == "__main__":
    create_order_mcp_server()
~~~

#### 修改 [SmartVoyage/mcp_server/mcp_knowledge_server.py](../SmartVoyage/mcp_server/mcp_knowledge_server.py)

~~~python
import os
from SmartVoyage.deployment.trace import tool_received
from SmartVoyage.knowledge.modes import DEFAULT_MODE, Mode
import json
from mcp.server.fastmcp import FastMCP
from SmartVoyage.knowledge.retrieve import search

server = FastMCP(name="KnowledgeTools", stateless_http=True, json_response=True,
                 host=os.getenv("SV_BIND_HOST", "127.0.0.1"), port=8004, log_level="ERROR")


# 把 Python 函数注册为可由主控调用的 MCP 工具。
@server.tool()
# 从上游调用进入 search_guides，形参取自本段所述调用点。
def search_guides(question: str, mode: Mode = DEFAULT_MODE) -> str:
    """检索自编景点资料，返回有效原文片段与来源版本。"""
    tool_received(server)
    if not question.strip() or len(question) > 2000:
        raise ValueError("问题长度不合法")
    # 将计算出来的结果交回上游调用者。
    return json.dumps(search(question, mode=mode), ensure_ascii=False)


if __name__ == "__main__":
    server.run(transport="streamable-http")
~~~

#### 修改 [SmartVoyage/knowledge/client.py](../SmartVoyage/knowledge/client.py)

~~~python
import os
from SmartVoyage.knowledge.modes import DEFAULT_MODE, Mode
import json
import requests
from SmartVoyage.deployment.trace import tool_headers
from .ingest import DOCS

# 从上游调用进入 lookup，形参取自本段所述调用点。
def lookup(question, mode: Mode = DEFAULT_MODE):
    # 在同一资源作用域执行下面的调用，离开作用域时自动收尾。
    with requests.Session() as client:
        client.trust_env = False
        # 向本地无状态 MCP 服务显式调用 search_guides。
        response = client.post(os.getenv("SV_KNOWLEDGE_MCP_URL", "http://127.0.0.1:8004/mcp"), timeout=40,
            headers={"Accept":"application/json, text/event-stream", **tool_headers()},
            json={"jsonrpc":"2.0", "id":1, "method":"tools/call",
                  "params":{"name":"search_guides","arguments":{"question":question, "mode":mode}}})
        response.raise_for_status()
        result = response.json()["result"]
        if result.get("isError"):
            raise RuntimeError("知识工具执行失败")
        # 工具将命中列表编码成 JSON 文本，这里还原为列表。
        return json.loads(result["content"][0]["text"])
~~~

#### 修改 [SmartVoyage/knowledge/index.py](../SmartVoyage/knowledge/index.py)

~~~python
import os
import hashlib
import json
from uuid import uuid4
import requests
from .embedding import embed, MODEL, DIM
from .ingest import chunks, DOCS

# 从上游调用进入 milvus，形参取自本段所述调用点。
def milvus(action, name, **params):
    # 在同一资源作用域执行下面的调用，离开作用域时自动收尾。
    with requests.Session() as client:
        client.trust_env = False
        r = client.post(os.getenv("SV_MILVUS_URL", "http://127.0.0.1:19530").rstrip("/") + "/v2/vectordb/" + action,
                        json=dict(collectionName=name, **params), timeout=30)
        r.raise_for_status()
        body = r.json()
        # HTTP 成功后仍要检查 Milvus 业务状态。
        if body["code"] != 0:
            raise RuntimeError(str(body.get("message", "Milvus error"))[:180])
        # 将计算出来的结果交回上游调用者。
        return body.get("data")

# 从上游调用进入 build，形参取自本段所述调用点。
def build(folder=DOCS, active=ACTIVE):
    rows = chunks(folder)
    # 模型、维度或任一片段变化都要重新建库。
    digest = hashlib.sha256(json.dumps([MODEL, DIM, rows], sort_keys=True).encode()).hexdigest()
    if active.exists():
        old = json.loads(active.read_text("utf8"))
        # 同时核对数据库中的集合，避免数据卷删除后误判为已建库。
        if old["digest"] == digest and milvus("collections/has", old["name"])["has"]:
            return old
    name = "sv_" + uuid4().hex  # 新集合构建完成后再切换。
    # 编码时加入景点名和主题，展示引用时仍使用原文。
    vectors = embed([f'{r["place"]} {r["topic"]} {r["text"]}' for r in rows])
    milvus("collections/create", name, dimension=DIM, metricType="COSINE", autoId=False,
           params={"consistencyLevel":"Strong"})
    for i in range(0, len(rows), 32):
        # 按相同下标组合元数据和向量，严格检查两侧长度。
        batch = [dict(r, vector=v) for r, v in zip(rows[i:i+32], vectors[i:i+32], strict=True)]
        result = milvus("entities/insert", name, data=batch)
        if result["insertCount"] != len(batch):
            raise RuntimeError("写入不完整")
    info = dict(name=name, model=MODEL, digest=digest, count=len(rows))
    active.parent.mkdir(exist_ok=True, parents=True)
    tmp = active.with_suffix("." + name)
    tmp.write_text(json.dumps(info), encoding="utf8")
    # 全部写入成功后原子替换本机索引指针，旧集合继续保留。
    tmp.replace(active)
    return info
~~~

<a id="e12-08"></a>

### E12.08　把运行、订单和支付写进可关联的 JSON 日志

Compose 设置 `SV_LOG_JSON=1`，项目日志从 `trace.py` 进入 `create_logger.py` 的 JSON 格式器，由 Docker 收集。这里的会话、Run、A2A、MCP、订单和支付编号分别追踪不同对象。

CA1521 查票保持只读。支付验收另外提交 `模拟预订 航班 2026-02-04 CA1521 商务舱 1张` 并确认报价。已提交的订单事务记录 `order.created`，回调与退款阶段记录 `payment_id`。回调日志在事务内部产生，状态以数据库提交结果为准。

RabbitMQ 地址由 `workers/broker.py` 从部署配置读取。找不到到期退款任务返回 False；供应商失败走重试；实测支付后余票减一，恢复项目退款后加回。

#### 修改 [SmartVoyage/create_logger.py](../SmartVoyage/create_logger.py)

~~~python
import json
import logging
import os
from datetime import datetime, timezone
from pathlib import Path

# 首次导入 config 模块时会加载 .env。文件末尾创建 Config 实例时再读 config.ini。
from SmartVoyage.config import Config


class JsonLog(logging.Formatter):
    # 从上游调用进入 format，形参取自本段所述调用点。
    def format(self, record):
        # 将计算出来的结果交回上游调用者。
        return json.dumps(
            {"time": datetime.fromtimestamp(record.created, timezone.utc).isoformat(),
             "level": record.levelname, "event": record.getMessage(),
             **getattr(record, "trace", {})},
            ensure_ascii=False,
        )


# 从上游调用进入 setup_logger，形参取自本段所述调用点。
def setup_logger(name, log_file="logs/app.log"):
    # 同一进程中，同名日志器会被复用。
    logger = logging.getLogger(name)
    if logger.handlers:
        # 已经绑定了输出渠道，直接复用。再次传入新路径也不会切换日志文件。
        return logger

    # 第一层过滤：日志器接收 DEBUG 及以上的记录，再交给各个处理器筛选。
    logger.setLevel(logging.DEBUG)
    # 停止向父日志器传递，避免父日志器再输出一次。
    logger.propagate = False

    # 例如 logs/app.log 的父目录是 logs。缺少的目录一并创建，已有目录可复用。
    # 两个输出渠道共用同一格式，依次显示日志器名称、时间、级别和正文。
    formatter = logging.Formatter("%(name)s - %(asctime)s - %(levelname)s - %(message)s")

    # 第二层过滤：终端默认写到标准错误流，只显示 INFO 及以上的记录。
    console = logging.StreamHandler()
    console.setLevel(logging.INFO)

    # 容器交给 Docker 采集 stdout/stderr，避免容器内日志文件无限增长。
    if os.getenv("SV_LOG_JSON") == "1":
        console.setFormatter(JsonLog())
        logger.addHandler(console)
        return logger

    Path(log_file).parent.mkdir(parents=True, exist_ok=True)
    # 文件默认以追加模式打开，保留 DEBUG 细节，方便事后排查。
    file = logging.FileHandler(log_file, encoding="utf-8")
    file.setLevel(logging.DEBUG)

    # 给两个处理器分别设置格式，再把它们挂到同一个日志器上。
    for handler in (console, file):
        handler.setFormatter(formatter)
        logger.addHandler(handler)
    return logger


# 首次导入本模块时，先从 Config 取日志路径，再创建其他模块可以直接导入的 logger。
logger = setup_logger("SmartVoyage", Config().log_file)
~~~

#### 修改 [SmartVoyage/orders/service.py](../SmartVoyage/orders/service.py)

~~~python
from SmartVoyage.deployment.trace import event
from datetime import datetime, timezone
from uuid import uuid4

from SmartVoyage.orders import quotes, repository
from SmartVoyage.services.storage import transaction

# 从上游调用进入 reserve，形参取自本段所述调用点。
def reserve(uid, rid, quote, decision):
    if uid != quote["owner"] or decision["version"] != quote["version"] or decision["accept"] is not True:
        raise ValueError("报价身份、版本或决定不匹配。")
    spec, original = quote["spec"], quote["product"]
    # 在同一资源作用域执行下面的调用，离开作用域时自动收尾。
    with transaction() as cur:
        # 同一运行的确认串行化，同时核验会话归属。
        cur.execute("SELECT r.id FROM sv_runs r JOIN sv_sessions s ON s.id=r.session_id "
                    "WHERE r.id=%s AND s.user_id=%s FOR UPDATE", (rid,uid))
        if not cur.fetchone():
            raise ValueError("运行不存在。")
        existing = repository.by_run(cur,uid,rid)
        if existing:
            if existing["quote_version"] != quote["version"]:
                raise ValueError("原订单的报价版本不匹配。")
            return existing
        goods = quotes.product(cur,spec)  # 加锁并复核天气、余票、价格上限。
        if goods != original:
            raise ValueError("价格或商品信息已变化，请重新报价。")
        if datetime.now(timezone.utc) >= datetime.fromisoformat(quote["expires"]):
            raise ValueError("报价已过期，请重新报价。")
        oid = str(uuid4())
        repository.take(cur,spec["kind"],goods["product_id"],spec["count"])
        repository.insert(cur,uid,rid,oid,quote["version"],spec,goods)
        order = repository.by_id(cur,uid,oid)
    # 订单事务提交后关联 Run 和订单号。
    event("order.created", order_id=oid, run_id=rid)
    return order
~~~

#### 修改 [SmartVoyage/payments/service.py](../SmartVoyage/payments/service.py)

~~~python
from uuid import uuid4
from SmartVoyage.deployment.trace import event as log_event

from SmartVoyage.orders import repository
from SmartVoyage.services.storage import transaction
from .provider import Provider
from .sandbox import MERCHANT

# 从上游调用进入 callback，形参取自本段所述调用点。
def callback(body, signature, provider: Provider):
    event = provider.verify(body,signature)
    # 在同一资源作用域执行下面的调用，离开作用域时自动收尾。
    with transaction() as cur:
        cur.execute("SELECT p.order_id,o.user_id FROM sv_payments p JOIN sv_orders o ON o.id=p.order_id "
                    "WHERE p.id=%s",(event.payment_id,))
        target = cur.fetchone()
        if not target:
            raise ValueError("未知支付流水")
        oid = target["order_id"]
        order = repository.by_id(cur,target["user_id"],oid,lock=True)
        pay = payment(cur,oid)

        # 校验通过才登记事件，篡改金额不能占用合法事件的去重键。
        if event.merchant != pay["merchant"] or event.currency != "CNY" or event.amount_cents != pay["amount_cents"]:
            raise ValueError("商户、币种或金额不匹配")
        if pay["provider_id"]:
            if pay["provider_id"] != event.event_id:
                raise ValueError("收款流水不匹配")
            return pay

        if pay["status"] != "pending":
            raise ValueError("支付状态不允许收款")
        expired = repository.expired(cur,oid) if order["status"]=="reserved" else None
        if expired:
            repository.release(cur,expired)
        closed = expired is not None or order["status"] != "reserved"
        state = "refund_pending" if closed else "paid"
        if not closed:
            cur.execute("UPDATE sv_orders SET status='paid' WHERE id=%s",(oid,))
        cur.execute("UPDATE sv_payments SET status=%s,provider_id=%s,retry_at=UTC_TIMESTAMP(6) WHERE id=%s",
                    (state,event.event_id,pay["id"]))
        cur.execute("INSERT INTO sv_payment_callbacks(event_id,payment_id) VALUES(%s,%s)",
                    (event.event_id,pay["id"]))
        # 在回调事务内记录 Run、订单与支付号，最终状态仍以提交为准。
        log_event("payment.callback_recorded", order_id=oid, payment_id=pay["id"], run_id=order["run_id"])
        # 将计算出来的结果交回上游调用者。
        return payment(cur,oid)

# 从上游调用进入 refund_once，形参取自本段所述调用点。
def refund_once(provider: Provider):
    # 领取到期任务时不持锁调用供应商。多进程重试由供应商退款幂等保护。
    with transaction() as cur:
        cur.execute("SELECT p.*,o.user_id FROM sv_payments p JOIN sv_orders o ON o.id=p.order_id "
                    "WHERE p.status='refund_pending' AND p.retry_at<=UTC_TIMESTAMP(6) "
                    "ORDER BY p.retry_at,p.id LIMIT 1")
        job = cur.fetchone()
    if not job:
        return False
    try:
        ref = provider.refund(job["id"],job["provider_id"],job["amount_cents"])
    except Exception:
        # 在同一资源作用域执行下面的调用，离开作用域时自动收尾。
        with transaction() as cur:
            cur.execute("UPDATE sv_payments SET refund_attempts=refund_attempts+1,"
                        "retry_at=UTC_TIMESTAMP(6)+INTERVAL 15 SECOND "
                        "WHERE id=%s AND status='refund_pending'", (job["id"],))
        return True
    # 在同一资源作用域执行下面的调用，离开作用域时自动收尾。
    with transaction() as cur:
        order = repository.by_id(cur,job["user_id"],job["order_id"],lock=True)
        current = payment(cur,job["order_id"])
        if current["status"] == "refund_pending":
            if order["status"] == "paid":
                repository.release(cur,order)
            cur.execute("UPDATE sv_payments SET status='refunded',refund_id=%s,"
                        "refund_attempts=refund_attempts+1,retry_at=NULL WHERE id=%s",(ref,job["id"]))
    # 退款处理事务退出后记录同一组编号。
    log_event("payment.refund_recorded", order_id=job["order_id"], payment_id=job["id"], run_id=order["run_id"])
    return True
~~~

#### 修改 [SmartVoyage/workers/broker.py](../SmartVoyage/workers/broker.py)

~~~python
import os

import pika

from SmartVoyage.config import Config

# 从上游调用进入 connect，形参取自本段所述调用点。
def connect():
    credentials = pika.PlainCredentials(
        os.getenv("SV_AMQP_USER", "voyage_worker"),
        os.getenv("SV_AMQP_PASSWORD", "smartvoyage-local-demo"),
    )
    # 将计算出来的结果交回上游调用者。
    return pika.BlockingConnection(pika.ConnectionParameters(
        host=os.getenv("SV_AMQP_HOST", "127.0.0.1"),
        port=int(os.getenv("SV_AMQP_PORT", "5673")), credentials=credentials,
        heartbeat=30, socket_timeout=3, stack_timeout=6, blocked_connection_timeout=5,
    ))
~~~

<a id="e12-09"></a>

### E12.09　备份 MySQL 与 SQLite，恢复到空项目

输入是明确的源项目名、私有环境文件、归档路径，以及一个不同名称的空目标项目。令牌缓存运行在 Redis，向量索引可由已有资料重建；归档保留 MySQL 与工作流检查点。

备份先暂停正在运行的写入服务，再导出 MySQL 逻辑 SQL 和 SQLite 快照，写到临时 ZIP 后发布，最后恢复原先运行的写入服务。恢复先检查项目和存量卷，再创建空 MySQL 并导入；待消费的发件箱记录重新置为待投递。

SQLite 尚未创建时归档里的对应成员为空；目标已有卷时保护检查拒绝导入。实测空项目恢复后保持已支付订单、7 张余票和待确认报价版本，随后退款恢复为 8 张。

#### 新增 [SmartVoyage/deployment/checkpoints.py](../SmartVoyage/deployment/checkpoints.py)

~~~python
"""Stream only the SQLite checkpoint volume. Run while the API is stopped."""
import sqlite3
import sys
from pathlib import Path
from tempfile import NamedTemporaryFile

DB = Path(__file__).resolve().parents[1] / "runtime" / "workflow.sqlite"


# 从上游调用进入 main，形参取自本段所述调用点。
def main():
    mode = sys.argv[1]
    DB.parent.mkdir(parents=True, exist_ok=True)
    if mode == "export":
        if DB.exists():
            # The SQLite backup API includes transactions still in a WAL file.
            with NamedTemporaryFile() as snapshot:
                # 在同一资源作用域执行下面的调用，离开作用域时自动收尾。
                with sqlite3.connect(DB) as source, sqlite3.connect(snapshot.name) as target:
                    # SQLite 自己把已提交数据复制到一致的独立快照。
                    source.backup(target)
                # 将检查点字节作为标准输出交回宿主机备份脚本。
                sys.stdout.buffer.write(Path(snapshot.name).read_bytes())
        return
    if mode != "import":
        raise SystemExit("expected export or import")
    if any(path.exists() for path in (DB, DB.with_suffix(".sqlite-wal"), DB.with_suffix(".sqlite-shm"))):
        raise SystemExit("checkpoint volume is not empty")
    # 从归档接收二进制检查点内容。
    payload = sys.stdin.buffer.read()
    if payload:
        temp = DB.with_suffix(".import")
        try:
            temp.write_bytes(payload)
            # 在同一资源作用域执行下面的调用，离开作用域时自动收尾。
            with sqlite3.connect(temp) as db:
                if db.execute("PRAGMA quick_check").fetchone() != ("ok",):
                    raise ValueError("invalid checkpoint database")
            # 完整性检查通过后再将临时文件移到正式检查点位置。
            temp.replace(DB)
        finally:
            temp.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
~~~

#### 新增 [SmartVoyage/deployment/backup.py](../SmartVoyage/deployment/backup.py)

~~~python
"""Offline logical backup and fresh-project restore for the E12 Compose stack."""
import argparse
import json
import os
from pathlib import Path
import subprocess
from tempfile import NamedTemporaryFile
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parents[2]
WRITERS = ("api", "worker", "refund", "order-mcp")
FILES = ("mysql.sql", "workflow.sqlite")
SEED = {"weather_data", "flight_tickets", "train_tickets", "concert_tickets"}
MYSQL = 'MYSQL_PWD="$MYSQL_ROOT_PASSWORD" mysql -u root travel_rag'
DUMP = ('MYSQL_PWD="$MYSQL_ROOT_PASSWORD" mysqldump -u root --single-transaction '
        '--no-tablespaces --set-gtid-purged=OFF travel_rag')
REQUEUE = ("UPDATE sv_order_outbox e LEFT JOIN sv_order_consumed c ON c.event_id=e.id "
           "SET e.published_at=NULL WHERE c.event_id IS NULL;")


class Stack:
    # 从上游调用进入 __init__，形参取自本段所述调用点。
    def __init__(self, project, env_file):
        self.project = project
        self.command = ["docker", "compose", "-p", project, "--env-file", str(env_file),
                        "-f", "compose.e12.yml"]

    # 从上游调用进入 run，形参取自本段所述调用点。
    def run(self, *args, capture=False, payload=None):
        return subprocess.run(
            [*self.command, *args], cwd=ROOT, check=True, input=payload,
            stdout=subprocess.PIPE if capture else None,
        ).stdout

    # 从上游调用进入 mysql，形参取自本段所述调用点。
    def mysql(self, command, payload=None):
        # 将计算出来的结果交回上游调用者。
        return self.run("exec", "-T", "mysql", "sh", "-ec", command, capture=True, payload=payload)

    # 从上游调用进入 checkpoint，形参取自本段所述调用点。
    def checkpoint(self, mode, payload=None):
        # 将计算出来的结果交回上游调用者。
        return self.run("run", "--rm", "--no-deps", "-T", "api", "python", "-m",
                        "SmartVoyage.deployment.checkpoints", mode, capture=True, payload=payload)


# 从上游调用进入 backup，形参取自本段所述调用点。
def backup(stack, archive):
    if archive.exists():
        raise ValueError("choose a new backup path")
    archive.parent.mkdir(parents=True, exist_ok=True)
    running = set(stack.run("ps", "--services", "--status", "running", capture=True).decode().splitlines())
    writers = sorted(running.intersection(WRITERS))
    if "mysql" not in running:
        raise ValueError("start the source MySQL service first")
    try:
        if writers:
            # 临时冻结当时正在运行的应用写入服务。
            stack.run("stop", *writers)
        sql = stack.mysql(DUMP)
        if b"CREATE TABLE" not in sql:
            raise ValueError("MySQL dump is incomplete")
        sqlite = stack.checkpoint("export")
        # 在同一资源作用域执行下面的调用，离开作用域时自动收尾。
        with NamedTemporaryFile(dir=archive.parent, delete=False) as temp:
            staged = Path(temp.name)
        try:
            # 在同一资源作用域执行下面的调用，离开作用域时自动收尾。
            with ZipFile(staged, "w", compression=ZIP_DEFLATED) as target:
                target.writestr("manifest.json", json.dumps({"schema": 1, "project": stack.project}))
                for name, data in zip(FILES, (sql, sqlite), strict=True):
                    target.writestr(name, data)
            # ZIP 全部落盘后才发布最终归档。
            staged.replace(archive)
        finally:
            staged.unlink(missing_ok=True)
    finally:
        if writers:
            # 无论备份结果怎样都尝试恢复此前运行的写入服务。
            stack.run("start", *writers)


# 从上游调用进入 restore，形参取自本段所述调用点。
def restore(stack, archive):
    # SQL is executable: only restore archives created from a trusted SmartVoyage instance.
    with ZipFile(archive) as source:
        if sorted(source.namelist()) != sorted((*FILES, "manifest.json")):
            raise ValueError("unexpected backup members")
        manifest = json.loads(source.read("manifest.json"))
        if manifest["schema"] != 1 or manifest["project"] == stack.project:
            raise ValueError("restore requires a different, empty Compose project")
        sql, sqlite = (source.read(name) for name in FILES)
    if b"CREATE TABLE" not in sql or (sqlite and not sqlite.startswith(b"SQLite format 3\0")):
        raise ValueError("backup payload is invalid")
    # Include stopped containers and detached volumes, so retries never overwrite a partially restored project.
    volumes = subprocess.check_output([
        "docker", "volume", "ls", "-q", "--filter", f"label=com.docker.compose.project={stack.project}"
    ]).strip()
    if volumes or stack.run("ps", "-aq", capture=True).strip():
        raise ValueError("restore target has existing volumes or containers")
    # 恢复前只启动目标 MySQL，先检查种子表。
    stack.run("up", "-d", "--wait", "mysql")
    tables = stack.mysql(MYSQL + ' -Nse "SHOW TABLES"').decode().splitlines()
    if set(tables) != SEED:
        raise ValueError("restore target schema is not a fresh seed database")
    stack.checkpoint("import", sqlite)
    # 把可信归档的业务 SQL 导入新的 MySQL 项目。
    stack.mysql(MYSQL, sql)
    # The fresh broker has no backlog. Re-publish only outbox events without a receipt.
    stack.mysql(MYSQL, REQUEUE.encode("utf-8"))


# 从上游调用进入 main，形参取自本段所述调用点。
def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["backup", "restore"])
    parser.add_argument("--project", required=True)
    parser.add_argument("--env-file", type=Path, default=ROOT / "SmartVoyage" / ".env")
    parser.add_argument("archive", type=Path)
    args = parser.parse_args()
    env_file = args.env_file.resolve()
    os.environ["SV_DEPLOY_ENV_FILE"] = str(env_file)
    stack = Stack(args.project, env_file)
    action = backup if args.action == "backup" else restore
    action(stack, args.archive.resolve())


if __name__ == "__main__":
    main()
~~~

<a id="e12-10"></a>

### E12.10　执行 HTTP 验收，复盘正常、空结果与失败

`smoke.py` 以就绪 API、可写入的隔离验收栈和私有账户文件路径为输入。默认注册、确认演示报价并走沙箱支付；`--live-model` 追加知识和行程；`--check-existing` 查恢复后原订单。

验收脚本轮询未出现的报价；超时或 HTTP 异常停止该次验收。`test/test_error_propagation.py` 的内存传输替身接收新增的请求头关键字参数。按手册约定只列测试用途与结果。

代码、离线回放、实际服务联调和外部接口分别登记。E12 验收结束，后续从实施计划表核对 P01、P02 的范围。

#### 新增 [SmartVoyage/deployment/smoke.py](../SmartVoyage/deployment/smoke.py)

~~~python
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


# 从上游调用进入 wait_until，形参取自本段所述调用点。
def wait_until(poll, seconds):
    deadline = monotonic() + seconds
    while monotonic() < deadline:
        value = poll()
        if value is not None:
            return value
        sleep(1)
    raise TimeoutError("operation did not finish before the deadline")


# 从上游调用进入 main，形参取自本段所述调用点。
def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", required=True)
    parser.add_argument("--account", type=Path, required=True, help="Private JSON file in an ignored directory")
    parser.add_argument("--check-existing", action="store_true")
    parser.add_argument("--live-model", action="store_true")
    args = parser.parse_args()

    # 在同一资源作用域执行下面的调用，离开作用域时自动收尾。
    with requests.Session() as client:
        # 从上游调用进入 request，形参取自本段所述调用点。
        def request(method, path, **kwargs):
            reply = client.request(method, args.url.rstrip("/") + path, timeout=20, **kwargs)
            reply.raise_for_status()
            # 将计算出来的结果交回上游调用者。
            return reply.json()

        # 确认 API 已就绪后再发验收请求。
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
        # 用新生成的 Run 编号轮询其待确认报价。
        quote = wait_until(lambda: next(
            (r["quote"] for r in request("POST", "/quotes/pending") if r["run_id"] == rid), None
        ), 25)
        confirmed = request("POST", f"/runs/{rid}/decision",
                            json={"version": quote["version"], "accept": True})
        oid = confirmed["order_id"]
        # 明确调用本机沙箱支付并核实状态。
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
            # 从上游调用进入 poll，形参取自本段所述调用点。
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
                # 核对日志或报告中的内容证据，避免只凭成功状态判断。
                evidence = ("09:00", "star.json") if name == "knowledge" else ("第1天", "第2天", "3000")
                if (result["status"] != "completed" or result["order_id"] is not None
                        or not all(fragment in result["text"] for fragment in evidence)):
                    raise RuntimeError(f"{name} response did not contain the expected evidence")


if __name__ == "__main__":
    main()
~~~

<a id="e12-cases"></a>

### 用同一句话复盘启动和运行

~~~text
启动：.dockerignore 过滤 → Dockerfile 构建 → Compose 创建独立网络和卷
  → MySQL 执行种子 SQL 与只读授权 → migrate 成功退出
  → MCP 工具和 A2A 卡片通过探测 → /ready → 网页就绪

运行：网页提交 CA1521 查询 → POST /runs 返回 202
  → 后台建立 Session / Run 日志上下文 → LangGraph 走票务查询
  → 主控派发 A2A Task → 专家建立 MCP 会话并生成请求号
  → 只读账号查询 MySQL → 最终 A2A Task → Run 状态与 SSE → 网页

独立写入验收：明确提出模拟预订 → 确认报价 → 订单 → 沙箱支付
  → 暂停写入并备份 MySQL 和 SQLite → 空项目恢复 → 同账号核对
  → 在恢复后的项目退款 → 库存回补
~~~

| 同一 CA1521 输入 | 实际结果 | 验证方式 |
|---|---|---|
| 正常 | `completed`，本地 MySQL 样例商务舱 2680 元、余票 8 张。 | 真实容器 HTTP、Chat Completions、A2A、MCP 和 MySQL。 |
| 空匹配 | MCP 返回 `no_data`，票务 Task 为 `input-required`，正文为「未找到票务数据，请确认查询条件。（本地MySQL样例）」。 | 同一问题走真实票务代码和内存 MCP，数据库替身返回空列表。 |
| 数据库连接失败 | 票务 Task 为 `failed`，错误码为 `DATABASE_UNAVAILABLE`，正文为「数据库服务暂时不可用，请稍后重试。」 | 同一问题走内存 MCP，在数据库连接处模拟 MySQL 错误 2003。 |

实际运行号为 `01996b04-065a-402b-971a-59097dfa8282`，A2A 任务号为 `task-3c1740af-f1aa-493c-8bc9-1329e6b2d914`，MCP 请求号为 `78861307-5317-4f33-835d-3bc4c4bd3469`。用同一 Task 编号核对主控的 `a2a.dispatched` 与专家的 `a2a.received`，再用相同 MCP 请求号核对 `mcp.dispatched` 与 `mcp.received`。启动时的探测和用户的查票请求是两次不同的调用。

<a id="e12-check"></a>

### 执行命令、问题与分层验收

从 `SmartVoyage-rebuild` 根目录执行。在本机私有 `SmartVoyage/.env` 中准备数据库、只读账号、Redis、RabbitMQ、支付沙箱及真实网关配置。如与旧项目端口冲突，可给验收项目指定备用 `SV_PUBLIC_API_PORT`、`SV_PUBLIC_WEB_PORT`。选择名称不同、没有旧容器和数据卷的恢复项目。

~~~powershell
# 只构建一次共享镜像。检查一次性迁移和常驻服务都达到预期状态。
docker compose --env-file SmartVoyage/.env -f compose.e12.yml build api
docker compose --env-file SmartVoyage/.env -f compose.e12.yml up -d --wait
docker compose --env-file SmartVoyage/.env -f compose.e12.yml ps -a
Invoke-RestMethod http://127.0.0.1:8010/ready

# 验证真实建库、知识问答、行程和沙箱支付。
docker compose --env-file SmartVoyage/.env -f compose.e12.yml run --rm index
python -m SmartVoyage.deployment.smoke --url http://127.0.0.1:8010 --account SmartVoyage/runtime/e12-account.json --live-model
docker compose --env-file SmartVoyage/.env -f compose.e12.yml logs --no-color api ticket-a2a ticket-mcp

# 备份与空项目恢复。恢复源与目标使用各自隔离的数据卷。
python -m SmartVoyage.deployment.backup backup --project smartvoyage-e12 SmartVoyage/runtime/e12-backup.zip
python -m SmartVoyage.deployment.backup restore --project smartvoyage-e12-restore SmartVoyage/runtime/e12-backup.zip

# 复用同一宿主端口前先停止原项目的网页及 API，再启动恢复项目和复查。
docker compose --env-file SmartVoyage/.env -p smartvoyage-e12 -f compose.e12.yml stop web api
docker compose --env-file SmartVoyage/.env -p smartvoyage-e12-restore -f compose.e12.yml up -d --wait
python -m SmartVoyage.deployment.smoke --url http://127.0.0.1:8010 --account SmartVoyage/runtime/e12-account.json --check-existing

# 本机项目虚拟环境与已有回归依赖准备好后，运行完整测试收集。
python -B -m unittest discover -s SmartVoyage/test -p "*test*.py"
~~~

| 验证层次 | 预期与实测 |
|---|---|
| 代码已写 | 9 个新增、19 个修改代码文件，覆盖镜像、编排、初始化、迁移、观测、备份与验收。自动化测试只登记用途与结果。 |
| 离线验证 | 全量 96 项通过；同一句 CA1521 的两个异常分支已用实际票务代码和内存 MCP 回放。 |
| 服务联调 | 空卷编排、迁移和就绪检查通过，CA1521 正常请求的实价与跨服务编号一致。支付预占后余票 8→7；原项目重启与空项目恢复后订单仍 `paid`，余票 7，待确认报价版本相同；恢复项目退款后余票 8。 |
| 真实外部接口 | Chat Completions 与 BGE-M3 Embeddings 已实测。Milvus 导入 7 个片段，星桥园返回 09:00 并有引用，两天、3000 元行程保留本地航班和指南来源，未提供的天气标为待核实。 |
| 已修正 | Windows 依赖锁定文件 CRLF 导致初次构建失败，改为在 Linux 镜像中过滤 `pywin32` 整行。多个服务并行构建同名镜像的冲突已修正为单次构建。库存验收由订单明细关联商品，退款号从订单列表核对，均完成复查。 |
| 未验证项 | 同一句 CA1521 的空匹配、断库未在完整容器环境中人为改数据或停库。实时铁路、实时和风天气及第三方支付未纳入本次验收。 |

[项目部署操作说明](../docs/E12-deployment.md) · [内存 MCP 断链测试入口](../SmartVoyage/test/test_error_propagation.py)

### 续学位置

E12 十步课程已完成。下一阶段按实施计划进入 **P01**；重新演练时可从第 02 步启动隔离栈，再用第 10 步和本节命令核对结果。
