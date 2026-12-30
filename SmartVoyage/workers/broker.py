"""E09 本地 RabbitMQ 连接与持久队列拓扑。"""
import os

import pika

from SmartVoyage.config import Config

Config()  # 复用项目 .env 的初始化。

QUEUE = "smartvoyage.orders"
DEAD = "smartvoyage.orders.dead"


def connect():
    credentials = pika.PlainCredentials(
        os.getenv("SV_AMQP_USER", "voyage_worker"),
        os.getenv("SV_AMQP_PASSWORD", "smartvoyage-local-demo"),
    )
    return pika.BlockingConnection(pika.ConnectionParameters(
        host=os.getenv("SV_AMQP_HOST", "127.0.0.1"),
        port=int(os.getenv("SV_AMQP_PORT", "5673")), credentials=credentials,
        heartbeat=30, socket_timeout=3, stack_timeout=6, blocked_connection_timeout=5,
    ))


def channel(connection):
    ch = connection.channel()
    ch.queue_declare(queue=DEAD, durable=True)
    ch.queue_declare(queue=QUEUE, durable=True, arguments={
        "x-dead-letter-exchange": "", "x-dead-letter-routing-key": DEAD,
    })
    ch.confirm_delivery()  # broker 确认后，发布端才更新 MySQL。
    return ch
