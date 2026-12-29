"""独立 worker，扫描、发布和消费各推进一批。"""
from contextlib import suppress
from time import sleep

from pika.exceptions import AMQPError

from SmartVoyage.create_logger import logger
from SmartVoyage.orders.repository import setup
from . import broker, consumer, publisher


def main():
    setup()
    connection = None
    try:
        while True:
            try:
                # 先扫 MySQL，即使 RabbitMQ 断开也会留下待投递事件。
                publisher.scan_due()
                if connection is None or connection.is_closed:
                    connection = broker.connect()
                    channel = broker.channel(connection)
                for _ in range(20):
                    if not publisher.publish_one(channel):
                        break
                for _ in range(40):
                    if not consumer.consume_one(channel):
                        break
                connection.process_data_events(time_limit=1)
            except Exception as exc:
                logger.warning("订单 worker 暂停重试 %s", type(exc).__name__)
                if connection and connection.is_open:
                    with suppress(AMQPError):
                        connection.close()
                connection = None
                sleep(2)
    finally:
        if connection and connection.is_open:
            with suppress(AMQPError):
                connection.close()


if __name__ == "__main__":
    main()
