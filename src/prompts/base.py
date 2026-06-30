"""
提示词参数数据载体 — 从 ChatService 状态到 Prompt 函数的桥梁。

将所有动态参数打包为一个 dataclass，避免每个 prompt 函数接收
一长串零散的参数。
"""
from dataclasses import dataclass, field


@dataclass
class PromptContext:
    """构建任意 LLM 提示词所需的全部动态上下文。

    由 ChatService._build_prompt_context(pet_state) 统一构建，
    然后分发给各个 prompt builder 函数。
    """
    # ── 人设文档（已从文件加载的完整文本）──
    persona_content: str = ""

    # ── 宠物身份与状态 ──
    pet_name: str = "桌宠"
    pet_level: int = 1
    pet_energy: float = 50.0
    pet_happiness: float = 50.0
    pet_playfulness: float = 50.0
    pet_inspiration: float = 30.0
    pet_age_days: float = 0.0

    # ── 用户信息 ──
    user_nickname: str = "老大"

    # ── 记忆 ──
    memory_summary: str = ""
    memory_facts: list[str] = field(default_factory=list)
