"""
感知汇总模块 — 将宠物状态 + 老大活动 + 环境信息打包为极简感知描述。

纯 Python，无 Qt 依赖。供大脑 (LLM) 决策使用。
感知描述控制在 150~250 中文字符，极省 token。
"""
from dataclasses import dataclass, field
from datetime import datetime

from src.activity_observer import ActivitySnapshot, describe_activity


# ══════════════════════════════════════════════════════════════════════
#  数据类
# ══════════════════════════════════════════════════════════════════════

_MOOD_MAP = {
    "sleeping": "睡觉中",
    "hungry":   "有点饿",
    "sleepy":   "有点困",
    "happy":    "开心",
    "sad":      "低落",
    "normal":   "正常",
}


@dataclass
class PerceptionSnapshot:
    """一次感知快照 — 宠物在某一时刻感知到的全部信息。"""
    # 宠物自身
    pet_name: str = "蓝团子"
    pet_mood: str = "normal"
    hunger: int = 80
    happiness: int = 80
    energy: int = 80
    intimacy: int = 50
    playfulness: int = 50
    inspiration: int = 30
    is_sleeping: bool = False
    level: int = 1
    exp_progress: float = 0.0  # 0.0 ~ 1.0
    age_days: float = 0.0

    # 老大活动
    typing_intensity: str = "idle"  # idle / light / normal / intense
    active_app: str = "other"
    text_activity: str = "idle"
    active_duration_min: float = 0.0
    idle_seconds: float = 0.0
    window_title: str = ""       # 原始窗口标题
    process_name: str = ""       # 原始进程名

    # 环境
    time_of_day: str = "morning"
    hour: int = 12
    minute: int = 0

    # 近期事件
    recent_events: list[str] = field(default_factory=list)

    # 计时
    seconds_since_last_brain_tick: float = 0.0
    seconds_since_last_user_chat: float = 0.0


# ══════════════════════════════════════════════════════════════════════
#  收集器
# ══════════════════════════════════════════════════════════════════════

def _time_of_day(hour: int) -> str:
    if 5 <= hour < 9:
        return "清晨"
    elif 9 <= hour < 12:
        return "上午"
    elif 12 <= hour < 14:
        return "中午"
    elif 14 <= hour < 18:
        return "下午"
    elif 18 <= hour < 21:
        return "傍晚"
    elif 21 <= hour < 24:
        return "晚上"
    else:
        return "深夜"


_EVENT_LABELS: dict[str, str] = {
    "user_away":       "老大刚才离开了",
    "user_returned":   "老大刚回来了",
    "level_up":        "我升级了",
    "long_work":       "老大已经工作很久了",
    "typing_intense":  "老大打字很激烈",
    "app_changed":     "老大切换了软件",
    "woke_up":         "我刚睡醒",
}


class PerceptionCollector:
    """从各子系统收集数据，生成感知快照和 LLM 描述。"""

    def collect(self, *,
                pet_state=None,
                input_state=None,
                activity_snapshot: ActivitySnapshot | None = None,
                recent_events: list[str] | None = None,
                seconds_since_last_brain_tick: float = 0.0,
                seconds_since_last_user_chat: float = 0.0,
                ) -> PerceptionSnapshot:
        """收集一次感知快照。"""
        now = datetime.now()

        snap = PerceptionSnapshot()

        # ── 宠物自身 ──
        if pet_state is not None:
            snap.pet_name = pet_state.name
            snap.pet_mood = _MOOD_MAP.get(
                pet_state.current_mood.value if hasattr(pet_state.current_mood, 'value')
                else str(pet_state.current_mood), "正常"
            )
            snap.hunger = int(pet_state.hunger)
            snap.happiness = int(pet_state.happiness)
            snap.energy = int(pet_state.energy)
            snap.intimacy = int(pet_state.intimacy)
            snap.playfulness = int(getattr(pet_state, 'playfulness', 50))
            snap.inspiration = int(getattr(pet_state, 'inspiration', 30))
            snap.is_sleeping = pet_state.is_sleeping
            snap.level = pet_state.level
            snap.exp_progress = pet_state.exp / max(1, pet_state.level * 100)
            snap.age_days = getattr(pet_state, 'age_days', 0.0)

        # ── 老大活动 ──
        if input_state is not None:
            snap.typing_intensity = getattr(input_state, 'typing_intensity', 'idle')

        if activity_snapshot is not None:
            snap.active_app = activity_snapshot.active_app
            snap.text_activity = activity_snapshot.text_activity
            snap.active_duration_min = activity_snapshot.active_duration_min
            snap.idle_seconds = activity_snapshot.idle_seconds
            snap.window_title = activity_snapshot.window_title
            snap.process_name = activity_snapshot.process_name

        # ── 环境 ──
        snap.hour = now.hour
        snap.minute = now.minute
        snap.time_of_day = _time_of_day(now.hour)

        # ── 事件 ──
        if recent_events:
            snap.recent_events = list(recent_events)

        # ── 计时 ──
        snap.seconds_since_last_brain_tick = seconds_since_last_brain_tick
        snap.seconds_since_last_user_chat = seconds_since_last_user_chat

        return snap

    def describe_for_llm(self, snap: PerceptionSnapshot) -> str:
        """将快照转为极简自然语言描述（中文 ~150 字）。

        格式：
        【宠物状态】Lv.X 心情 饱腹/体力/开心度 醒/睡
        【老大状态】活动描述
        【时间】时间描述
        """
        lines = []

        # ── 宠物 ──
        state_str = "醒着" if not snap.is_sleeping else "睡觉中"
        pet_line = (
            f"【宠物状态】Lv.{snap.level} {snap.pet_mood} "
            f"精力{snap.energy} 心情{snap.happiness} "
            f"调皮{snap.playfulness} 灵感{snap.inspiration} {state_str}"
        )
        lines.append(pet_line)

        # ── 老大 ──
        if snap.is_sleeping and snap.idle_seconds < 10:
            owner_line = "老大似乎就在旁边"
        elif snap.idle_seconds > 120:
            mins = int(snap.idle_seconds / 60)
            owner_line = f"老大离开 {mins} 分钟了"
        else:
            # 使用 activity_observer 的描述
            fake_snap = ActivitySnapshot(
                active_app=snap.active_app,
                text_activity=snap.text_activity,
                active_duration_min=snap.active_duration_min,
                idle_seconds=snap.idle_seconds,
                window_title=snap.window_title,
                process_name=snap.process_name,
            )
            owner_line = describe_activity(fake_snap)

            # 补充打字强度
            if snap.typing_intensity and snap.typing_intensity != "idle":
                intensity_label = {
                    "light": "慢速打字",
                    "normal": "正常速度打字",
                    "intense": "快速打字",
                }.get(snap.typing_intensity, "")
                if intensity_label and intensity_label not in owner_line:
                    owner_line = owner_line.replace("老大", f"老大{intensity_label}", 1)
                    if "老大" not in owner_line:
                        owner_line = f"老大{intensity_label}，" + owner_line

        lines.append(f"【老大状态】{owner_line}")

        # ── 时间 ──
        lines.append(f"【时间】{snap.time_of_day} {snap.hour}:{snap.minute:02d}")

        # ── 事件 ──
        if snap.recent_events:
            event_texts = []
            for e in snap.recent_events:
                label = _EVENT_LABELS.get(e, e)
                event_texts.append(label)
            lines.append(f"【事件】{'，'.join(event_texts)}")

        return "\n".join(lines)


