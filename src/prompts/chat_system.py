"""
聊天 System Prompt 构建器。

拼接顺序（从上到下，优先级递减）：
  1. 人设文档 — 角色底层人格，用户可编辑，一切的基础
  2. 系统补充 — 当前状态数值 + 语气调节 + 行为约束
  3. 记忆上下文 — 用户告诉过你的事
"""
from .base import PromptContext


def build_chat_system_prompt(ctx: PromptContext, tone_text: str) -> str:
    """构建聊天接口的完整 system prompt。

    设计要点：
      - 人设文档在前，不覆盖其身份定义（名字、性格、背景）
      - 状态数值作为补充信息提供给 LLM 参考
      - 语气指令来自 state_tone，直接嵌入不另起标题
      - 称呼、回复长度等行为约束放在末尾
    """
    blocks: list[str] = []

    # ════════════════════════════════════════════════════════════
    #  第一部分：角色设定（用户可编辑的基础人格）
    # ════════════════════════════════════════════════════════════
    if ctx.persona_content:
        blocks.append(ctx.persona_content)

    # ════════════════════════════════════════════════════════════
    #  第二部分：当前状态 & 行为指引（系统动态补充）
    # ════════════════════════════════════════════════════════════
    supplement = _build_supplement(ctx, tone_text)
    blocks.append(supplement)

    # ════════════════════════════════════════════════════════════
    #  第三部分：记忆（老大告诉过你的事）
    # ════════════════════════════════════════════════════════════
    memory_block = _build_memory_block(ctx)
    if memory_block:
        blocks.append(memory_block)

    return "\n\n".join(blocks)


def _build_supplement(ctx: PromptContext, tone_text: str) -> str:
    """构建系统补充块 — 状态数值 + 语气 + 行为约束。"""
    lines: list[str] = []

    # ── 状态数值 ──
    lines.append(
        f"[系统提示] 你当前的名字是「{ctx.pet_name}」，等级 Lv.{ctx.pet_level}，"
        f"已陪伴老大 {int(ctx.pet_age_days)} 天。"
    )
    lines.append(
        f"当前属性（0~100）：精力 {int(ctx.pet_energy)}，"
        f"心情 {int(ctx.pet_happiness)}，调皮度 {int(ctx.pet_playfulness)}，"
        f"灵感 {int(ctx.pet_inspiration)}。"
    )

    # ── 语气调节（根据属性值动态变化）──
    if tone_text:
        lines.append("\n根据你当前的状态，调整说话语气：")
        lines.append(tone_text)

    # ── 行为约束 ──
    lines.append("")
    lines.append("回复时请注意：")
    lines.append("- 保持简短，一般 1~3 句话即可")
    lines.append("- 老大问网站或工具时，可以在回复里附带完整的 https:// 链接方便点击")
    nickname = ctx.user_nickname
    if nickname != "老大":
        lines.append(f"- 称呼用户为「{nickname}」")
    else:
        lines.append("- 称呼用户为「老大」")

    return "\n".join(lines)


def _build_memory_block(ctx: PromptContext) -> str:
    """构建记忆上下文块。"""
    parts: list[str] = []

    if ctx.memory_summary:
        parts.append(f"关于老大的长期记忆：{ctx.memory_summary}")

    if ctx.memory_facts:
        facts_str = "；".join(ctx.memory_facts)
        parts.append(f"老大告诉过你这些事：{facts_str}")

    return "\n".join(parts) if parts else ""
