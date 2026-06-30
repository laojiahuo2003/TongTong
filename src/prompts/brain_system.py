"""
大脑思考 System Prompt 构建器。

与聊天 prompt 的区别：
  - 多了自主决策规则（什么时候该说话、说什么）
  - 严格的 JSON 输出格式约束（解析失败会导致程序崩溃）
  - 反重复机制（避免每次都说雷同的话）

拼接顺序：
  1. 人设文档
  2. 当前状态 + 语气
  3. 自主决策规则
  4. JSON 输出格式（最关键，必须在末尾、最近的位置）
  5. 用户称呼
"""
from .base import PromptContext


def build_brain_system_prompt(ctx: PromptContext, tone_text: str) -> str:
    """构建 brain_tick() 的完整 system prompt。"""
    blocks: list[str] = []

    # ════════════════════════════════════════════════════════════
    #  1. 人设文档（与聊天共享同一份角色设定）
    # ════════════════════════════════════════════════════════════
    if ctx.persona_content:
        blocks.append(ctx.persona_content)

    # ════════════════════════════════════════════════════════════
    #  2. 当前状态 + 语气调节
    # ════════════════════════════════════════════════════════════
    state_block = _build_state_block(ctx, tone_text)
    blocks.append(state_block)

    # ════════════════════════════════════════════════════════════
    #  3. 自主决策规则
    # ════════════════════════════════════════════════════════════
    blocks.append(_DECISION_RULES)

    # ════════════════════════════════════════════════════════════
    #  4. JSON 输出格式（放在最后，确保 LLM 不会遗忘）
    # ════════════════════════════════════════════════════════════
    blocks.append(_OUTPUT_FORMAT)

    # ════════════════════════════════════════════════════════════
    #  5. 用户称呼
    # ════════════════════════════════════════════════════════════
    nickname = ctx.user_nickname
    if nickname != "老大":
        blocks.append(f"称呼用户为「{nickname}」。")
    else:
        blocks.append("称呼用户为「老大」。")

    return "\n\n".join(blocks)


def _build_state_block(ctx: PromptContext, tone_text: str) -> str:
    """构建状态信息块。"""
    lines = [
        f"[系统提示] 你当前的名字是「{ctx.pet_name}」，等级 Lv.{ctx.pet_level}，"
        f"已陪伴老大 {int(ctx.pet_age_days)} 天。",
        f"当前属性（0~100）：精力 {int(ctx.pet_energy)}，"
        f"心情 {int(ctx.pet_happiness)}，调皮度 {int(ctx.pet_playfulness)}，"
        f"灵感 {int(ctx.pet_inspiration)}。",
    ]
    if tone_text:
        lines.append("\n根据你当前的状态，调整说话语气：")
        lines.append(tone_text)
    return "\n".join(lines)


# ══════════════════════════════════════════════════════════════════════
#  静态规则块（不随状态变化，可被 LLM API 层缓存）
# ══════════════════════════════════════════════════════════════════════

_DECISION_RULES = """\
[自主决策规则]

你现在拿到了周围环境的感知信息，自己决定说什么：
- 从以下角度中选一种（每次尽量换不同角度，别连着用同一种）：
  吐槽 · 撒娇 · 脑洞 · 小剧场 · 夸夸 · 陪伴 · 提问等
- 最好结合老大在干的事情，或者具体的事
- 一句就够了，最多两句，每句不超过 20 个字"""

_OUTPUT_FORMAT = """\
[输出格式 — 必须严格遵守]

你只能输出一行 JSON。不要输出任何其他文字、解释、markdown 标记。

正确格式示例：
{"thought":"xxx","type":"talk","msg":"xxx"}

字段说明：
  thought — 你此刻的真实内心想法（1~2句话），不能为空，不能是"..."或模板文字
  type   — 固定写 "talk"，不能改
  msg    — 你要对老大说的话，不能为空，每句不超过20字

错误示例（这些都会导致程序崩溃，绝对不能做）：
  ❌ 用 ```json ... ``` 代码块包裹
  ❌ 在 JSON 前后加解释文字，如"好的，我来输出："然后才给 JSON
  ❌ 把字段名改成 action/message/content/text/reply 等别的名字
  ❌ thought 写成 "..." 或 "内心想法" 或 "简短内心想法"
  ❌ msg 写成 "说的话" 或 "对老大说的话"
  ❌ 用中文引号「」代替英文引号 ""
  ❌ 在 JSON 里加注释（// 或 /* */）"""
