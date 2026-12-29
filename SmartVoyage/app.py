#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
文件名: app.py
描述: SmartVoyage 旅行智能助手前端（Streamlit）。
      UI 层重构：轻量、干净的旅行科技风。
      业务逻辑（意图识别、A2A 路由、结果汇总）保持不变。
"""
import os
import sys
from datetime import datetime

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import httpx
from SmartVoyage.utils import subscriber
import pytz
import streamlit as st
from langchain_openai import ChatOpenAI
from SmartVoyage.services import chat as shared  # 页面只管理交互，任务编排由共享层执行。
from SmartVoyage.utils.transport import TaskClient  # 每个页面会话独立缓存专家客户端。

conf = shared.conf  # 使用统一网关配置。
AGENT_URLS = shared.AGENT_URLS  # 与 HTTP 和命令行共享专家地址。

AGENTS_INFO = {
    "WeatherQueryAssistant": {
        "icon": "🌤️",
        "name": "天气查询助手",
        "desc": "查询城市天气、温度、风力与日出日落等气象信息。",
        "port": "5005",
        "accent": "weather",
    },
    "TicketQueryAssistant": {
        "icon": "🎫",
        "name": "票务查询助手",
        "desc": "查询火车票、机票、演唱会余票与票价。",
        "port": "5006",
        "accent": "ticket",
    },
    "TicketOrderAssistant": {
        "icon": "🛒",
        "name": "票务预订助手",
        "desc": "根据查询结果模拟预订，不出票、不扣款。",
        "port": "5007",
        "accent": "order",
    },
}

QUICK_EXAMPLES = [
    ("🌤️", "查北京天气", "北京今天天气怎么样"),
    ("✈️", "查京沪机票", "查一下 2025-10-28 从北京到上海的机票"),
    ("🎫", "模拟订票报价", "模拟预订 航班 2026-02-04 CA1521 商务舱 2张"),
    ("🏞️", "推荐北京景点", "推荐北京必去的景点"),
]


# ---------------------------------------------------------------
# 自定义样式
# ---------------------------------------------------------------
CSS = """
<style>
:root {
    --brand: #2563eb;
    --brand-2: #0ea5e9;
    --brand-3: #06b6d4;
    --ink: #0f172a;
    --muted: #64748b;
    --line: #e2e8f0;
    --soft: #f6f9fd;
    --card: #ffffff;
}

html, body, [class*="st-"] {
    font-family: "Inter", "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif;
}

.stApp {
    background:
        radial-gradient(1100px 420px at 8% -8%, rgba(37, 99, 235, 0.10), transparent 60%),
        radial-gradient(900px 420px at 100% 0%, rgba(14, 165, 233, 0.10), transparent 55%),
        #f6f9fd;
}

[data-testid="stHeader"] { background: transparent; }
[data-testid="stToolbar"] { visibility: hidden; }
#MainMenu, footer { visibility: hidden; }

.block-container {
    max-width: 1450px;
    padding-top: 1.15rem;
    padding-bottom: 1.5rem;
}

/* 侧边栏 */
[data-testid="stSidebar"] {
    background: rgba(255, 255, 255, 0.88);
    border-right: 1px solid var(--line);
    backdrop-filter: blur(14px);
    min-width: 292px;
    max-width: 320px;
}
[data-testid="stSidebarCollapseButton"] {
    display: none;
}
[data-testid="stSidebar"] * { color: #334155; }
[data-testid="stSidebar"] .stButton > button {
    background: #ffffff;
    border: 1px solid var(--line);
    border-radius: 12px;
    color: #334155;
    text-align: left;
    white-space: normal;
    height: auto;
    min-height: 2.8rem;
    padding: 0.65rem 0.8rem;
}
[data-testid="stSidebar"] .stButton > button:hover {
    border-color: #93c5fd;
    background: #f8fbff;
    color: var(--brand);
    transform: translateX(2px);
}

.brand {
    display: flex;
    align-items: center;
    gap: 0.7rem;
    padding: 0.4rem 0 1rem 0;
}
.brand-mark {
    width: 42px;
    height: 42px;
    border-radius: 13px;
    display: flex;
    align-items: center;
    justify-content: center;
    font-size: 22px;
    background: linear-gradient(135deg, #2563eb, #06b6d4);
    color: #ffffff;
    box-shadow: 0 12px 24px rgba(37, 99, 235, 0.20);
}
.brand-title { color: #0f172a; font-weight: 700; font-size: 1.05rem; line-height: 1.1; }
.brand-sub { color: #64748b; font-size: 0.72rem; margin-top: 0.12rem; }

.side-title {
    color: #94a3b8;
    font-size: 0.72rem;
    font-weight: 700;
    letter-spacing: 0.08em;
    text-transform: uppercase;
    margin: 1rem 0 0.45rem 0;
}
.side-note {
    margin-top: 1rem;
    padding: 0.8rem 0.85rem;
    border-radius: 14px;
    background: #f8fbff;
    border: 1px solid #e2e8f0;
    color: #64748b;
    font-size: 0.78rem;
    line-height: 1.6;
}
.side-note code {
    background: #e8f1ff;
    color: #2563eb;
    padding: 0.05rem 0.3rem;
    border-radius: 6px;
    font-size: 0.74rem;
}

/* Hero 头部 */
.hero {
    position: relative;
    overflow: hidden;
    padding: 1.25rem 1.5rem;
    border-radius: 22px;
    background: linear-gradient(120deg, #1d4ed8 0%, #2563eb 34%, #0ea5e9 68%, #06b6d4 100%);
    color: #ffffff;
    box-shadow: 0 20px 44px rgba(37, 99, 235, 0.18);
    margin-bottom: 0.85rem;
}
.hero::after {
    content: "";
    position: absolute;
    right: -60px;
    top: -80px;
    width: 240px;
    height: 240px;
    border-radius: 50%;
    background: rgba(255, 255, 255, 0.12);
}
.hero-kicker {
    display: inline-block;
    padding: 0.22rem 0.55rem;
    border-radius: 999px;
    background: rgba(255, 255, 255, 0.16);
    border: 1px solid rgba(255, 255, 255, 0.22);
    font-size: 0.72rem;
    letter-spacing: 0.04em;
    margin-bottom: 0.6rem;
}
.hero h1 { color: #ffffff; font-size: 1.65rem; margin: 0 0 0.3rem 0; }
.hero p { color: rgba(255, 255, 255, 0.88); margin: 0; max-width: 880px; }

/* 顶部 Agent 状态 */
.agent-pill {
    height: 100%;
    display: flex;
    align-items: center;
    gap: 0.7rem;
    background: #ffffff;
    border: 1px solid var(--line);
    border-radius: 16px;
    padding: 0.72rem 0.8rem;
    box-shadow: 0 8px 22px rgba(15, 23, 42, 0.04);
    transition: transform 0.18s ease, box-shadow 0.18s ease;
}
.agent-pill:hover {
    transform: translateY(-2px);
    box-shadow: 0 14px 28px rgba(15, 23, 42, 0.07);
}
.agent-pill .icon {
    width: 38px;
    height: 38px;
    min-width: 38px;
    border-radius: 12px;
    display: flex;
    align-items: center;
    justify-content: center;
    font-size: 19px;
}
.agent-pill.weather .icon { background: #e8f4ff; }
.agent-pill.ticket .icon { background: #eef6ff; }
.agent-pill.order .icon { background: #f1f7ff; }
.agent-pill .meta { min-width: 0; }
.agent-pill .meta b { display: block; color: #0f172a; font-size: 0.94rem; }
.agent-pill .meta span { color: #64748b; font-size: 0.74rem; }
.agent-pill .status {
    margin-left: auto;
    white-space: nowrap;
    color: #16a34a;
    font-size: 0.72rem;
    background: #f0fdf4;
    border: 1px solid #bbf7d0;
    border-radius: 999px;
    padding: 0.22rem 0.5rem;
}

/* 欢迎语 */
.welcome {
    padding: 1rem 1.1rem;
    border-radius: 16px;
    border: 1px dashed #bfdbfe;
    background: #ffffff;
    color: #64748b;
    margin-bottom: 0.85rem;
    box-shadow: 0 8px 22px rgba(15, 23, 42, 0.03);
}

/* 聊天气泡 */
div[data-testid="stChatMessage"] {
    border-radius: 16px;
    padding: 0.75rem 0.9rem;
    margin: 0.42rem 0;
    border: 1px solid var(--line);
    background: #ffffff;
    box-shadow: 0 8px 22px rgba(15, 23, 42, 0.035);
}
div[data-testid="stChatMessage"]:has(div[data-testid="stChatMessageAvatarUser"]) {
    background: linear-gradient(135deg, #2563eb, #0ea5e9);
    border: none;
}
div[data-testid="stChatMessage"]:has(div[data-testid="stChatMessageAvatarUser"]) [data-testid="stMarkdownContainer"] {
    color: #ffffff;
}
div[data-testid="stChatMessage"]:has(div[data-testid="stChatMessageAvatarUser"]) [data-testid="stCaptionContainer"] {
    color: rgba(255, 255, 255, 0.72);
}
div[data-testid="stChatMessage"] [data-testid="stMarkdownContainer"] { color: #1e293b; }
div[data-testid="stChatMessage"] [data-testid="stCaptionContainer"] {
    color: #475569;
    font-size: 0.74rem;
    font-weight: 600;
    letter-spacing: 0.01em;
}
div[data-testid="stChatMessage"]:has(div[data-testid="stChatMessageAvatarUser"]) [data-testid="stCaptionContainer"] {
    color: rgba(255, 255, 255, 0.90);
}

/* 路由标签 */
.route-tag {
    margin-top: 0.35rem;
    color: #2563eb;
    font-size: 0.78rem;
}
.agent-chip {
    display: inline-block;
    padding: 0.05rem 0.5rem;
    border-radius: 999px;
    background: #e8f1ff;
    color: #2563eb;
    border: 1px solid #bfdbfe;
    font-size: 0.72rem;
    margin-right: 0.22rem;
}

/* 右侧能力卡片 */
.panel-title {
    color: #0f172a;
    font-weight: 700;
    font-size: 0.98rem;
    margin: 0.2rem 0 0.55rem 0;
}
.agent-card {
    position: relative;
    background: #ffffff;
    border: 1px solid var(--line);
    border-radius: 18px;
    padding: 0.9rem 0.95rem;
    margin-bottom: 0.75rem;
    box-shadow: 0 8px 22px rgba(15, 23, 42, 0.04);
}
.agent-card-head {
    display: flex;
    align-items: center;
    gap: 0.65rem;
    margin-bottom: 0.5rem;
}
.agent-card .icon {
    width: 38px;
    height: 38px;
    border-radius: 12px;
    display: flex;
    align-items: center;
    justify-content: center;
    font-size: 19px;
}
.agent-card.weather .icon { background: #e8f4ff; }
.agent-card.ticket .icon { background: #eef6ff; }
.agent-card.order .icon { background: #f1f7ff; }
.agent-card-name { color: #0f172a; font-weight: 700; }
.agent-card-ver {
    margin-left: auto;
    font-size: 0.68rem;
    color: #94a3b8;
    background: #f8fafc;
    border: 1px solid #e2e8f0;
    padding: 0.1rem 0.4rem;
    border-radius: 999px;
}
.agent-card-desc { color: #64748b; font-size: 0.82rem; line-height: 1.55; }

.tip-card {
    background: #f8fbff;
    border: 1px solid #e2e8f0;
    border-radius: 18px;
    padding: 0.85rem 0.95rem;
    color: #475569;
    font-size: 0.82rem;
    line-height: 1.75;
}
.tip-card code {
    background: #e8f1ff;
    color: #2563eb;
    padding: 0.05rem 0.3rem;
    border-radius: 6px;
    font-size: 0.78rem;
}

/* 输入框：与浅色主题融为一体 */
[data-testid="stChatInput"] {
    background: #ffffff;
    border: 1px solid #dbe3ef;
    border-radius: 18px;
    padding: 0.32rem 0.55rem;
    box-shadow: 0 12px 28px rgba(15, 23, 42, 0.07);
    transition: border-color 0.18s ease, box-shadow 0.18s ease;
}
[data-testid="stChatInput"] > div,
[data-testid="stChatInput"] [data-baseweb="base-input"],
[data-testid="stChatInput"] [data-baseweb="textarea"] {
    background: #ffffff !important;
    border: none !important;
    box-shadow: none !important;
    color: #0f172a !important;
}
[data-testid="stChatInput"]:focus-within {
    border-color: #93c5fd;
    box-shadow: 0 0 0 3px rgba(37, 99, 235, 0.08), 0 14px 30px rgba(15, 23, 42, 0.08);
}
[data-testid="stChatInput"] textarea {
    min-height: 56px;
    border: none;
    background: transparent !important;
    color: #0f172a !important;
    caret-color: #2563eb !important;
    font-weight: 500;
    box-shadow: none;
}
[data-testid="stChatInput"] textarea::placeholder {
    color: #475569 !important;
    opacity: 1 !important;
    font-weight: 400;
}
[data-testid="stChatInput"] button {
    color: #2563eb;
    background: transparent;
}
.stButton > button {
    border-radius: 12px;
    border: 1px solid var(--line);
    background: #ffffff;
    color: #334155;
}
.stButton > button:hover {
    border-color: #93c5fd;
    color: var(--brand);
    background: #f8fbff;
}

/* 页脚 */
.footer {
    text-align: center;
    color: #94a3b8;
    font-size: 0.78rem;
    padding: 0.9rem 0 0.1rem 0;
}
</style>
"""

def initialize_session():
    # 每个浏览器会话有独立状态，脚本重跑时保留已经创建的对象。
    state = st.session_state
    state.setdefault("messages", [])
    state.setdefault("pending_prompt", None)
    state.setdefault("pending_processing", None)
    state.setdefault("agent_urls", AGENT_URLS.copy())
    state.setdefault("a2a_clients", {})
    state.setdefault("conversation_history", "")
    if "llm" not in state and not getattr(state, "token", None):
        state.llm = shared.create_model(ChatOpenAI)  # 页面重跑时复用当前会话的模型。


def previous_messages():
    return shared.history(st.session_state.messages)  # 排除页面刚写入的本轮输入。


def intent_agent(user_input):
    return shared.recognize(st.session_state.llm, previous_messages(), user_input)  # 保留 R08 调用入口。


def agent_display_name(agent_name):
    return AGENTS_INFO.get(agent_name, {}).get("name", agent_name)


def agent_for_intent(intent):
    # R01 的配置只含远程专家。景点推荐走本地模型。
    return conf.intent.get(intent)


def get_agent_client(agent_name):
    if agent_name not in st.session_state.a2a_clients:
        url = st.session_state.agent_urls[agent_name]
        st.session_state.a2a_clients[agent_name] = TaskClient(url)
    return st.session_state.a2a_clients[agent_name]


def make_job(index, intent, query):
    return shared.make_job(index, intent, query, previous_messages())  # 兼容 R08 单个任务的构造入口。


def agent_pill_html(name, info):
    return f"""
    <div class="agent-pill {info['accent']}">
      <div class="icon">{info['icon']}</div>
      <div class="meta"><b>{info['name']}</b><span>:{info['port']}</span></div>
      <span class="status">已配置</span>
    </div>
    """


def agent_card_html(name, info):
    return f"""
    <div class="agent-card {info['accent']}">
      <div class="agent-card-head">
        <div class="icon">{info['icon']}</div>
        <div class="agent-card-name">{info['name']}</div>
        <span class="agent-card-ver">v1.0</span>
      </div>
      <div class="agent-card-desc">{info['desc']}</div>
    </div>
    """


# ---------------------------------------------------------------
# 处理一轮对话
# ---------------------------------------------------------------
def retrieval_args(state):
    # 使用默认设置时省略字段，兼容旧版请求。重跑页面也沿用提交时的选择。
    mode = getattr(state, "pending_mode", None)
    return {"mode": mode} if mode else {}


def generate_response(prompt, preview=None):
    answer = shared.chat(prompt, previous_messages(), llm=st.session_state.llm,  # 页面只传本轮上下文。
                         client_for=get_agent_client, preview=preview, planner=intent_agent,
                         **retrieval_args(st.session_state))  # 预览回调在页面线程执行。
    return answer.text, answer.agents  # 现有渲染与历史记录代码仍接收两个值。


def save_answer(response, agents):
    state = st.session_state
    now = datetime.now(pytz.timezone("Asia/Shanghai")).strftime("%H:%M:%S")
    state.messages.append({"role": "assistant", "content": response, "time": now, "agents": agents})
    state.conversation_history = previous_messages()


def process_input(prompt):
    """供一次性展示路径使用，调用前已记录用户输入。"""
    save_answer(*generate_response(prompt))


def stream_pipeline(prompt):
    # 同一脚本线程内刷新 Streamlit。快的专家先显示，内容按意图索引排列。
    status = st.empty()
    status.caption("正在分析意图并调用专家…")
    area = st.empty()
    state = st.session_state
    partial = state.setdefault("previews", {}) if getattr(state, "token", None) else {}

    def preview(index, text):
        partial[index] = text
        visible = [partial[i] for i in sorted(partial) if partial[i].strip()]
        if visible:
            status.caption("正在生成回答…")
            area.markdown("\n\n".join(visible))
        else:
            area.empty()

    if getattr(state, "token", None):
        if not state.get("active"):
            state.active = subscriber.request("/runs", state.token, prompt=prompt,
                                              session_id=state.get("sid"), **retrieval_args(state))  # 首轮为 None。
            state.sid = state.active["session_id"]
        if partial:
            preview(*next(iter(partial.items())))  # 页面重跑时重绘已收到的快照。
        result = subscriber.follow(state.token, state.active, preview, status)
        response, agents = result["text"], result["agents"]
    else:
        response, agents = generate_response(prompt, preview)  # 保留原本的本地模型入口。
    status.empty()
    # 覆盖预览，确保最后一句、附加明细或错误提示完整，历史只保存一次。
    area.markdown(response)
    return response, agents


# ---------------------------------------------------------------
# 侧边栏
# ---------------------------------------------------------------
def quote_cards(state):
    # 每次从服务端读取属于登录用户的原报价，包括刷新或重启前的暂停任务。
    try:
        pending = subscriber.request("/quotes/pending",state.token)
        for item in pending:
            rid, q = item["run_id"], item["quote"]
            with st.container(border=True):
                st.subheader("待确认的模拟报价")
                st.write(item["text"])
                st.caption("版本 "+q["version"])
                yes,no = st.columns(2)
                accept = yes.button("确认模拟预订",key="yes_"+rid,type="primary")
                reject = no.button("拒绝报价",key="no_"+rid)
                if accept or reject:
                    result = subscriber.request(f"/runs/{rid}/decision",state.token,
                                                version=q["version"],accept=accept)
                    if state.get("sid") != item["session_id"]:
                        state.messages = []
                        save_answer(item["text"],[])
                    state.sid = item["session_id"]
                    save_answer(result["text"],result["agents"])
                    st.rerun()
        return bool(pending)
    except httpx.HTTPError:
        st.warning("报价接口不可用，请核对 API 版本或重新登录，暂不提交新任务。")
        return True


def order_cards(state):
    with st.expander("我的演示订单"):
        try:
            for order in subscriber.get("/orders",state.token):
                oid = order["id"]
                status = {"reserved":"已预占","paid":"已沙箱支付","cancelled":"已取消"}[order["status"]]
                payment_status = order.get("payment_status")
                st.write(f'{order["description"]} {order["seat"]} × {order["quantity"]} · '
                         f'{order["total"]} 元 · {status}')
                st.caption(oid)
                if payment_status == "refund_pending":
                    st.caption("退款处理中")
                if payment_status == "refunded":
                    st.caption("已退款，退款号 " + order["refund_id"])
                if order["status"] == "reserved" and st.button("模拟支付",key="pay_"+oid):
                    subscriber.request(f"/orders/{oid}/sandbox/pay",state.token)
                    st.rerun()
                if order["status"] == "paid" and payment_status == "paid" and st.button("申请沙箱退款",key="refund_"+oid):
                    subscriber.request(f"/orders/{oid}/refund",state.token)
                    st.rerun()
                if order["status"]=="reserved" and st.button("取消并释放库存",key="cancel_"+oid):
                    subscriber.request(f"/orders/{oid}/cancel",state.token)
                    st.rerun()
        except httpx.HTTPError:
            st.warning("订单接口暂不可用。")


def render_page():
    st.set_page_config(
        page_title="SmartVoyage · A2A 旅行智能助手",
        layout="wide",
        page_icon="🧳",
        initial_sidebar_state="expanded",
    )


    st.markdown(CSS, unsafe_allow_html=True)
    state = st.session_state
    if "llm" not in state and not getattr(state, "token", None):
        with st.form("login", clear_on_submit=True):
            name = st.text_input("用户名（3–48 位字母、数字或下划线）")
            password = st.text_input("密码（12–128 位）", type="password")
            login = st.form_submit_button("登录")
            register = st.form_submit_button("注册")
        if login or register:
            try:
                body = dict(username=name, password=password)
                if register:
                    subscriber.request("/auth/register", **body)
                    st.success("注册成功，请登录。")
                else:
                    state.token = subscriber.request("/auth/login", **body)["access_token"]
                    st.rerun()
            except httpx.HTTPStatusError as exc:
                st.error(f"请求失败（{exc.response.status_code}），请检查账号、密码及请求频率。")
            except httpx.TransportError:
                st.error("请检查 8010 API 服务。")
        return
    initialize_session()
    with st.sidebar:
        st.markdown(
            """
            <div class="brand">
              <div class="brand-mark">🧳</div>
              <div>
                <div class="brand-title">SmartVoyage</div>
                <div class="brand-sub">A2A Travel Copilot</div>
              </div>
            </div>
            """,
            unsafe_allow_html=True,
        )

        # 只控制需要知识库的任务，保持原有 POST /runs 地址不变。
        choices = {"使用默认设置": None, "向量检索": "vector",
                   "混合检索（向量 + BM25）": "hybrid", "混合检索 + 重排": "rerank"}
        selected = st.selectbox("知识检索方式", list(choices), key="retrieval_choice",
                                disabled=bool(state.get("pending_processing") or state.get("active")))
        st.caption("默认使用混合检索 + 重排。仅影响景点知识问答和行程规划。")

        if getattr(state, "token", None) and st.button("退出登录"):
            try:
                subscriber.request("/auth/logout", state.token)
            except httpx.HTTPError:
                st.warning("仅清除本页登录状态。")
            state.clear()
            st.rerun()

        if st.button("新对话", width="stretch", disabled=bool(state.get("active"))):
            state.sid = None  # 下轮创建新会话，不删除数据库历史。
            state.previews = {}
            st.session_state.pending_processing = None
            st.session_state.pending_prompt = None
            st.session_state.messages = []
            st.session_state.conversation_history = ""
            st.rerun()

        st.markdown('<div class="side-title">快捷体验</div>', unsafe_allow_html=True)
        for emoji, label, example in QUICK_EXAMPLES:
            if st.button(f"{emoji}  {label}", width="stretch", key=f"example_{label}"):
                st.session_state.pending_prompt = example

        st.markdown(
            """
            <div class="side-note">
              <b>使用提示</b><br>
              天气：<code>北京今天天气怎么样</code><br>
              查询：<code>查 2025-10-28 北京到上海的机票</code><br>
              预订：<code>预订一张北京到上海的火车票</code><br>
              推荐：<code>推荐北京必去的景点</code>
            </div>
            """,
            unsafe_allow_html=True,
        )


    # ---------------------------------------------------------------
    # 主界面
    # ---------------------------------------------------------------
    st.markdown(
        """
        <div class="hero">
          <div class="hero-kicker">A2A · MULTI-AGENT TRAVEL</div>
          <h1>SmartVoyage 旅行智能助手</h1>
          <p>查天气、比票价、规划旅程。所有预订均为模拟，不出票、不扣款。</p>
        </div>
        """,
        unsafe_allow_html=True,
    )

    status_cols = st.columns(3)
    for col, (name, info) in zip(status_cols, AGENTS_INFO.items()):
        with col:
            st.markdown(agent_pill_html(name, info), unsafe_allow_html=True)

    chat_col = st.container()

    with chat_col:
        if not st.session_state.messages:
            st.markdown(
                '<div class="welcome">👋 您好！我可以帮您查天气、查火车票 / 机票 / 演出票、订票，还可以推荐景点。'
                '试试左侧栏的快捷示例～</div>',
                unsafe_allow_html=True,
            )

        for message in st.session_state.messages:
            role = message["role"]
            with st.chat_message(role, avatar="🧑" if role == "user" else "🤖"):
                st.markdown(message["content"])
                if role == "assistant" and message.get("agents"):
                    chips = " ".join(
                        f'<span class="agent-chip">{agent_display_name(name)}</span>' for name in message["agents"]
                    )
                    st.markdown(f'<div class="route-tag">本次调度：{chips}</div>', unsafe_allow_html=True)
                st.caption(f"🕒 {message.get('time', '')}")

        if st.session_state.pending_processing:
            prompt = st.session_state.pending_processing
            with st.chat_message("assistant", avatar="🤖"):
                try:
                    response, routed_agents = stream_pipeline(prompt)
                except httpx.HTTPError as exc:
                    code = exc.response.status_code if isinstance(exc, httpx.HTTPStatusError) else None
                    if code == 401:
                        state.clear()
                        st.error("登录已失效，请重新登录。")
                    elif state.get("active"):
                        st.warning("连接中断，点击下方按钮继续读取原任务。")
                    else:
                        state.pending_processing = None  # 未收到编号时禁止自动重复 POST。
                        st.error(f"提交未确认（{code or '网络异常'}），请核实后再操作。")
                    if st.button("继续读取" if state.get("active") else "返回"):
                        st.rerun()
                    return
                if routed_agents:
                    chips = " ".join(
                        f'<span class="agent-chip">{agent_display_name(name)}</span>' for name in routed_agents
                    )
                    st.markdown(f'<div class="route-tag">本次调度：{chips}</div>', unsafe_allow_html=True)
                now = datetime.now(pytz.timezone("Asia/Shanghai")).strftime("%H:%M:%S")
                st.caption(f"🕒 {now}")

            save_answer(response, routed_agents)
            state.pending_processing = state.active = None
            state.previews = {}
            st.rerun()

        if state.get("token"):
            order_cards(state)
            if quote_cards(state):
                return
        prompt = None
        user_input = st.chat_input("请输入旅行需求，例如「北京到上海的机票」…")
        if st.session_state.pending_prompt:
            prompt = st.session_state.pending_prompt
            st.session_state.pending_prompt = None
        elif user_input:
            prompt = user_input

        if prompt:
            now = datetime.now(pytz.timezone("Asia/Shanghai")).strftime("%H:%M:%S")
            st.session_state.messages.append({"role": "user", "content": prompt, "time": now})
            # 先保存用户气泡，下一次重跑再处理任务。
            state.pending_mode = choices[selected]  # 固定本轮选择，避免重跑时串用。
            st.session_state.pending_processing = prompt
            st.rerun()


if __name__ == "__main__":
    render_page()
