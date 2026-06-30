"""休息提醒核心逻辑 — 纯 Python 模块,零 Qt 依赖,可单测。

状态机:
  IDLE ──(用户活跃)──> ACTIVE ──(工作时长到)──> REMINDING
  REMINDING ──(接受休息)──> RESTING ──(休息完成)──> IDLE
  REMINDING ──(稍后再说/关闭)──> ACTIVE (重置计时)
  任意状态 ──(空闲 > idle_reset_threshold)──> IDLE (检测到自然休息)

RESTING 阶段:单一倒计时,提示语在休息期间循环轮播,每 20 秒切换一条。
now_fn 可注入,便于单测。时间基准用 time.monotonic(),免受系统时钟回拨影响。

注意：空闲时间由调用方通过 idle_seconds 参数传入（由 ActivityObserver 统一提供），
本模块不再自行追踪最后活跃时间。
"""
from __future__ import annotations
from enum import Enum, auto
import time

from src.timer_core import Countdown


# ── 休息提示语（休息期间循环轮播）─────────────────────────────────
REST_TIPS: list[str] = [
    "闭上眼睛，放松眼部肌肉",
    "向远处眺望，缓解眼疲劳",
    "转动脖子，放松颈椎",
    "耸耸肩，转一转肩膀",
    "喝口水，补充水分",
    "站起来走动一下",
]

# 提示语轮播间隔（秒）
_TIP_INTERVAL = 20

# 默认配置
DEFAULT_CONFIG: dict = {
    "work_duration":        45,   # 连续工作分钟数,到达后触发提醒
    "rest_duration":        5,    # 休息时长（分钟）
    "idle_reset_threshold": 5,    # 空闲分钟数,超时则判定为"自然休息"并重置计时（与宠物睡眠阈值一致）
    "snooze_duration":      5,    # "稍后再说"冷却分钟数
    "enabled":              True,
}

# 提醒气泡自动消失时间（秒）
_REMIND_AUTO_DISMISS = 30


class RestReminderEvent(Enum):
    """update() 返回的事件,告诉调用方需要做什么 UI 动作。"""
    NONE = auto()
    TIME_TO_REST = auto()      # 该休息了 → 显示提醒气泡
    REST_COMPLETED = auto()    # 休息倒计时到 → 清理 UI + 说话


class RestReminderState(Enum):
    IDLE = auto()
    ACTIVE = auto()
    REMINDING = auto()
    RESTING = auto()


class RestReminderCore:
    """休息提醒核心状态机,纯逻辑,无 Qt 依赖。"""

    def __init__(self, config: dict | None = None, now_fn=time.monotonic):
        self.cfg = dict(DEFAULT_CONFIG)
        if config:
            self.cfg.update({k: v for k, v in config.items() if k in DEFAULT_CONFIG})
        self._now = now_fn

        self._state = RestReminderState.IDLE
        self._work_start = 0.0          # monotonic: ACTIVE 开始时间
        self._remind_start = 0.0        # monotonic: REMINDING 开始时间
        self._snoozed_until = 0.0       # monotonic: 冷却结束时间

        # 休息中状态
        self._rest_start = 0.0          # monotonic: RESTING 开始时间
        self._rest_cd = Countdown(now_fn=now_fn)   # 整个休息的倒计时

    # ── 属性 ────────────────────────────────────────────────────────
    @property
    def state(self) -> RestReminderState:
        return self._state

    @property
    def enabled(self) -> bool:
        return self.cfg["enabled"]

    @enabled.setter
    def enabled(self, val: bool):
        self.cfg["enabled"] = val
        if not val:
            self.reset()

    # ── 控制方法 ────────────────────────────────────────────────────
    def reset(self) -> None:
        """完全重置到 IDLE。切换开关/自然休息/休息完成时调用。"""
        self._state = RestReminderState.IDLE
        self._work_start = 0.0
        self._remind_start = 0.0
        self._snoozed_until = 0.0
        self._rest_start = 0.0
        self._rest_cd.stop()

    def start_rest(self) -> None:
        """用户点击'开始休息',进入 RESTING 状态。"""
        self._state = RestReminderState.RESTING
        self._rest_start = self._now()
        self._rest_cd.start(self.cfg["rest_duration"] * 60)

    def snooze(self) -> None:
        """用户点击'稍后再说',回 ACTIVE 并设冷却期。"""
        self._state = RestReminderState.ACTIVE
        self._snoozed_until = self._now() + self.cfg["snooze_duration"] * 60
        self._work_start = self._now()  # 重置工作时间计数
        self._remind_start = 0.0

    def dismiss(self) -> None:
        """提醒气泡被关闭/自动消失,回 ACTIVE 重新计时。"""
        self._state = RestReminderState.ACTIVE
        self._work_start = self._now()
        self._remind_start = 0.0

    # ── 每帧更新 ────────────────────────────────────────────────────
    def update(self, dt_seconds: float, idle_seconds: float) -> RestReminderEvent:
        """每帧从 _tick() 调用。返回事件告知调用方需要做的 UI 动作。

        Args:
            dt_seconds: 帧间隔
            idle_seconds: 统一空闲秒数（由 ActivityObserver 提供，单一数据源）
        """
        if not self.cfg["enabled"]:
            return RestReminderEvent.NONE

        now = self._now()
        idle_reset_sec = self.cfg["idle_reset_threshold"] * 60
        is_user_active = idle_seconds < 60  # 60 秒内有输入视为活跃

        # ── 自然休息检测:任意状态 → IDLE ──
        # 注意：RESTING 状态下不触发自然休息，因为用户正在引导休息中，
        # 空闲是预期行为。否则 idle_reset 会抢在 REST_COMPLETED 之前重置状态。
        if idle_seconds >= idle_reset_sec and self._state != RestReminderState.RESTING:
            if self._state != RestReminderState.IDLE:
                self.reset()
            return RestReminderEvent.NONE

        # ── IDLE: 用户开始活跃 → ACTIVE ──
        if self._state == RestReminderState.IDLE:
            if is_user_active:
                self._state = RestReminderState.ACTIVE
                self._work_start = now
            return RestReminderEvent.NONE

        # ── ACTIVE: 累计工作 → 触发提醒 ──
        if self._state == RestReminderState.ACTIVE:
            if self._snoozed_until > 0 and now < self._snoozed_until:
                return RestReminderEvent.NONE

            work_elapsed = now - self._work_start
            if work_elapsed >= self.cfg["work_duration"] * 60:
                self._state = RestReminderState.REMINDING
                self._remind_start = now
                return RestReminderEvent.TIME_TO_REST
            return RestReminderEvent.NONE

        # ── REMINDING: 等待用户操作或自动消失 ──
        if self._state == RestReminderState.REMINDING:
            if now - self._remind_start >= _REMIND_AUTO_DISMISS:
                self.dismiss()
            return RestReminderEvent.NONE

        # ── RESTING: 等待倒计时结束 ──
        if self._state == RestReminderState.RESTING:
            if self._rest_cd.is_done:
                self.reset()
                return RestReminderEvent.REST_COMPLETED
            return RestReminderEvent.NONE

        return RestReminderEvent.NONE

    # ── 查询方法 ────────────────────────────────────────────────────
    def get_work_progress(self) -> float:
        """0.0 ~ 1.0,ACTIVE 状态下的工作进度。"""
        if self._state != RestReminderState.ACTIVE:
            return 0.0
        elapsed = self._now() - self._work_start
        total = self.cfg["work_duration"] * 60
        if total <= 0:
            return 0.0
        return min(1.0, max(0.0, elapsed / total))

    def get_rest_remaining(self) -> float:
        """休息剩余秒数。"""
        return self._rest_cd.remaining

    def get_rest_progress(self) -> float:
        """休息进度 0.0 ~ 1.0。"""
        return self._rest_cd.fraction

    def get_current_tip(self) -> str:
        """返回当前应显示的提示语,每 _TIP_INTERVAL 秒轮播一条。
        不在 RESTING 状态时返回空字符串。"""
        if self._state != RestReminderState.RESTING:
            return ""
        elapsed = self._now() - self._rest_start
        index = int(elapsed / _TIP_INTERVAL) % len(REST_TIPS)
        return REST_TIPS[index]
