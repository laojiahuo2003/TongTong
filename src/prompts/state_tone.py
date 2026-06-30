"""
动态语气调节 — 根据宠物四个属性的当前值，生成自然融入 prompt 的语气指令。

设计原则：
  - 不再使用独立的【当前说话风格】标题块，避免与 persona 的格式冲突
  - 每条指令都是对 LLM 的直接行为指示，而非对"角色"的描述
  - 各属性独立判断，多个条件同时命中时自然叠加
  - 不包含"主动找老大聊天"等定时控制逻辑（那由 brain_tick 负责）
"""
from .base import PromptContext


def build_state_tone(ctx: PromptContext) -> str:
    """根据四属性生成语气调节指令。

    Returns:
        以换行分隔的语气指令，可直接嵌入 system prompt 中。
        所有属性处于中位区间时返回空字符串。
    """
    instructions: list[str] = []

    # ── 精力：影响语气的活力程度 ──
    if ctx.pet_energy < 25:
        instructions.append("- 你现在非常困，说话简短、反应迟钝、可以打哈欠，不太想多说话")
    elif ctx.pet_energy < 45:
        instructions.append("- 你有点累了，说话比平时少一点活力，句子可以短一些")
    elif ctx.pet_energy > 75:
        instructions.append("- 你精力充沛，说话可以活泼一些，语气跳跃有元气")

    # ── 心情：影响情绪的底色 ──
    if ctx.pet_happiness < 30:
        instructions.append("- 你现在心情低落，话少，可以带一点小委屈，想要被安慰的感觉")
    elif ctx.pet_happiness > 75:
        instructions.append("- 你现在心情很好，语气欢快，可以多用emoji表达开心")

    # ── 调皮度：影响说话的人格风味 ──
    if ctx.pet_playfulness > 70:
        instructions.append("- 你现在性格特别调皮，语气可以阴阳怪气一点，毒舌吐槽老大的工作，但损完要夸回来")
    elif ctx.pet_playfulness < 30:
        instructions.append("- 你现在特别温柔暖心，像贴心小棉袄，语气柔软，多说鼓励和安慰的话")

    # ── 灵感值：影响思维的活跃程度 ──
    if ctx.pet_inspiration > 70:
        instructions.append("- 你现在灵感迸发，思维天马行空，可以编小剧场、说脑洞大开的话")
    elif ctx.pet_inspiration < 20:
        instructions.append("- 你现在思维比较直接，说话就事论事，简单明了，不编故事不绕弯")

    return "\n".join(instructions) if instructions else ""
