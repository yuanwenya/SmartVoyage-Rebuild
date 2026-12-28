"""E02 HTTP 数据模型。"""
from SmartVoyage.knowledge.modes import DEFAULT_MODE, Mode
from typing import Literal
from uuid import UUID
from pydantic import BaseModel, ConfigDict, Field, SecretStr


class Credentials(BaseModel):
    model_config = ConfigDict(extra="forbid")  # 额外的用户号和权限字段会被拒绝。
    username: str = Field(pattern=r"^[A-Za-z0-9_]{3,48}$")  # 用户名只接收字母、数字和下划线。
    password: SecretStr = Field(min_length=12, max_length=128)  # 日志与对象表示隐藏密码。


class NewSession(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    title: str = Field(default="新对话", min_length=1, max_length=100)  # 允许先建空会话。


class RunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)  # 拒绝 E01 的客户端 history。
    prompt: str = Field(min_length=1, max_length=2000)
    mode: Mode = DEFAULT_MODE  # 省略时采用混合检索加重排。
    session_id: UUID | None = None  # 首轮可省略。历史由服务器读取，禁止传入他人的消息。


class Run(BaseModel):
    run_id: UUID  # 一次运行。
    session_id: UUID  # 多轮对话共用。
    status: Literal["queued", "running", "completed", "input_required", "partial", "failed"]  # 沿用原有的六种状态。
    order_id: UUID | None = None  # E08 确认成功时返回持久化订单号。
    text: str = ""
    agents: list[str] = Field(default_factory=list)  # 每个运行独立记录参与专家。
