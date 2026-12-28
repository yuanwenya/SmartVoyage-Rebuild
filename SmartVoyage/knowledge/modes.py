"""API、图状态和 MCP 共用的检索选项。"""
from typing import Literal

Mode = Literal["vector", "hybrid", "rerank"]
DEFAULT_MODE: Mode = "rerank"
