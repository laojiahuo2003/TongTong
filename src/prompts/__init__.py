"""
提示词模板包。

每个模块负责构建一种 system prompt，通过 PromptContext 接收动态参数。
chat_service.py 不再包含任何 LLM 提示词字符串。
"""

from .base import PromptContext
from . import state_tone
from . import chat_system
from . import brain_system
from . import activity_summary

__all__ = [
    "PromptContext",
    "state_tone",
    "chat_system",
    "brain_system",
    "activity_summary",
]
