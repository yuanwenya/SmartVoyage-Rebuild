"""R06 交互客户端，只连接 5007，不直接访问数据库或模拟工具。"""
import asyncio
import uuid

from SmartVoyage.utils.transport import TaskClient
from python_a2a import Message, MessageRole, Task, TaskState, TextContent

from SmartVoyage.create_logger import logger


async def main():
    client = TaskClient("http://127.0.0.1:5007")
    try:
        card = client.agent_card
        logger.info("%s %s %s", card.name, card.description, card.version)
        for skill in card.skills or []:
            logger.info("%s %s 示例 %s", skill.name, skill.description, skill.examples)
    except Exception as exc:
        logger.error("无法读取订票卡片 %s", type(exc).__name__)

    while True:
        query = input("输入完整模拟订票需求，exit 退出：").strip()
        if query.lower() == "exit":
            break
        if not query:
            continue
        try:
            message = Message(content=TextContent(text=query), role=MessageRole.USER)
            task = Task(id="task-" + str(uuid.uuid4()), message=message.to_dict())
            logger.info("发送任务 %s", task.id)
            reply = await client.send_task_async(task)
            logger.info("任务状态 %s", reply.status.state)
            if reply.status.state == TaskState.COMPLETED:
                print(reply.artifacts[0]["parts"][0]["text"])
            else:
                print(reply.status.message["content"]["text"])
                error = reply.metadata.get("error")
                if error:
                    print(f"错误码 {error['code']}，来源 {error['source']}，"
                          f"可稍后重试 {error['retryable']}")
        except Exception as exc:
            logger.error("请求失败 %s", type(exc).__name__)


if __name__ == "__main__":
    print("SmartVoyage 模拟订票客户端，不实际购票。")
    asyncio.run(main())
