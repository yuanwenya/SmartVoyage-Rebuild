"""E01 命令行入口，保留 R07 的交互命令。"""
from langchain_openai import ChatOpenAI  # 构建命令行模型。
from python_a2a import AgentNetwork  # 保留 cards 命令需要的专家网络。
from SmartVoyage.services import chat as shared  # 共用模型、历史、路由和汇总。
from SmartVoyage.utils.transport import TaskClient  # 专家客户端。

messages = []  # 仅属于当前终端，不被 API 导入。
agent_network = llm = None  # 启动时初始化。
agent_urls = shared.AGENT_URLS  # 统一地址来源。


def initialize_system():
    global agent_network, llm
    agent_network = AgentNetwork(name="旅行助手网络")
    for name, url in agent_urls.items():
        agent_network.add(name, TaskClient(url))  # 注册客户端，不负责启动专家进程。
    llm = shared.create_model(ChatOpenAI)  # 沿用统一网关超时配置。
    messages.clear()  # 新终端从空历史开始。


def route(prompt):
    answer = shared.chat(prompt, shared.history(messages), llm=llm,  # 只传过去三轮。
                         client_for=agent_network.get_agent, order_last=True)  # 保留 R07 的回执顺序。
    return answer.text  # 终端只打印正文。


def process_user_input(prompt):
    response = route(prompt)  # 先生成，再成对追加消息。
    messages.append({"role": "user", "content": prompt})
    messages.append({"role": "assistant", "content": response})
    print(f"\n助手回复：\n{response}\n")
    return response


def display_agent_cards():
    print("\nAgent Cards")
    for name, url in agent_urls.items():
        card = agent_network.get_agent_card(name)
        print(f"\n{name}  地址：{url}")
        if card:
            print(f"技能：{card.skills}\n描述：{card.description}\n状态：已读取卡片")
        else:
            print("状态：未读取到卡片")


def main():
    initialize_system()
    print("SmartVoyage 旅行助手 | 仅模拟订票 | cards 查看卡片，quit 退出")
    display_agent_cards()
    while True:
        try:
            prompt = input("\n请输入您的问题：").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if prompt.lower() == "quit":
            break
        if prompt.lower() == "cards":
            display_agent_cards()
        elif prompt:
            process_user_input(prompt)
   # print("感谢使用 SmartVoyage！\nPowered by 黑马程序员 | 基于 Agent2Agent 的旅行助手系统 v2.0")


if __name__ == "__main__":
    main()
