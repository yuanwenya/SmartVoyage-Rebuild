"""E02 连接与事务边界。"""
import os
from contextlib import contextmanager
import mysql.connector
from redis import Redis
from SmartVoyage.config import Config

conf = Config()  # 先加载项目 .env。
cache = Redis(host=os.getenv("SV_REDIS_HOST", "127.0.0.1"),
              port=int(os.getenv("SV_REDIS_PORT", "6389")), password=os.getenv("SV_REDIS_PASSWORD"),  # 仅连接本机 Compose 暴露的端口。
              decode_responses=True, socket_timeout=2, socket_connect_timeout=2)  # Redis 使用独立连接池。


@contextmanager  # 把生成器变成可以用 with 调用的事务。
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
