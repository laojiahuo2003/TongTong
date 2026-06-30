from __future__ import annotations

import math
import os
import random
import sys
import time
from datetime import datetime

# ── 单实例锁：阻止重复启动 ──────────────────────────────────────
from src.single_instance import ensure_single_instance
ensure_single_instance("XiaotongDesktopPet_SingleInstance")

from PyQt5.QtCore import (Qt, QTimer, QPoint, QRectF, pyqtSignal)
from PyQt5.QtGui import (QPainter, QIcon, QCursor, QColor, QFont,
                         QBrush, QPen, QPainterPath)
from PyQt5.QtWidgets import (
    QApplication, QWidget, QMenu, QAction,
    QSystemTrayIcon, QSlider, QWidgetAction, QLabel,
    QLineEdit, QCheckBox, QComboBox, QPushButton,
    QHBoxLayout, QVBoxLayout,
)

# Windows 高 DPI 感知：让托盘图标、窗口在高分屏上正常显示
if sys.platform == "win32":
    import ctypes
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)   # Per-Monitor DPI Aware
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()     # fallback for Win8.0
        except Exception:
            pass

# Qt 高 DPI 缩放：让控件随 DPI 等比放大，避免打包后文字裁切
# 必须在 QApplication 创建前调用
QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)

from src.user_data import migrate_old_data
migrate_old_data()  # 首次启动：旧数据迁移到用户目录

# ── 日志配置：PET_DEBUG=1 开启 LLM 调试输出 ────────────────────
import logging
logging.basicConfig(
    level=logging.DEBUG if os.environ.get("PET_DEBUG") else logging.WARNING,
    format="[%(name)s] %(levelname)s: %(message)s",
)

from src.pet_state import PetState, PetAction
from src.pet_animator import PetAnimator
from src.pet_renderer_sprite import SpriteRenderer as PetRenderer
from src.bubble_widget import BubbleWidget
from src.input_monitor import InputMonitor, InputState
from src.game_systems import GameSystems
from src.chat_service import ChatService
from src.snap_system import SnapSystem, TASKBAR_MARGIN
from src.window_pinner import WindowPinner
from src.timer_core import Countdown, format_remaining
from src.countdown_float import CountdownFloat
from src.reminder_bubble import ReminderBubbleManager
from src.reminder_window import ReminderWindow
from src.pomodoro import PomodoroTimer, FOCUS, SHORT_BREAK
from src import pomodoro_store
from src import rest_reminder_store
from src.rest_reminder import RestReminderCore, RestReminderEvent, RestReminderState
from src.rest_reminder_ui import RestReminderBubble, GuidedRestOverlay
from src.activity_observer import ActivityObserver, ActivityBuffer
from src.pet_perception import PerceptionCollector
from src.history_state import HistoryStateStore

PET_SIZE = 210   # 基准值，main() 中根据屏幕逻辑高度重新计算
PET_WINDOW_MARGIN = 20   # 窗口四周透明 padding，_sync_window_pos 中用到
FPS = 60
SAVE_EVERY = 30
_DESIGN_H = 1440  # 设计基准：2560×1440 @ 100% DPI 下的逻辑屏幕高度

from src.dialogue_data import (
    DIALOGUES as _DIALOGUES,
    FOCUS_ENCOURAGE as _FOCUS_ENCOURAGE,
    KEYWORD_ANIM as _KEYWORD_ANIM,
    pick_dialogue as _pick,
    mood_to_str as _mood_to_str,
)
from src.spring_physics import spring_tick, spring_converged, lerp_to
from src.particle_utils import tick_particles


class PetWindow(QWidget):
    _brain_decision = pyqtSignal(object, str)  # decision dict | None, error str

    def __init__(self):
        super().__init__()
        self._brain_decision.connect(self._on_brain_decision)

        # DPI 等比缩放系数（与 status_panel._ui_scale 同公式）
        _scr = QApplication.primaryScreen()
        self._ui_scale = min(1.0, _scr.geometry().height() / _DESIGN_H) if _scr else 1.0

        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setFixedSize(PET_SIZE + 40, PET_SIZE + 40)

        self.state    = PetState()
        self.animator = PetAnimator()
        self.renderer = PetRenderer(size=PET_SIZE)
        self.renderer.on_action_done = self._on_anim_done
        self.bubble   = BubbleWidget()
        self.game     = GameSystems()
        self.chat_svc = ChatService()
        # 屏幕震动 & 火花（需在 _sync_window_pos 前初始化）
        self._shake_intensity    = 0.0
        self._shake_x            = 0.0
        self._shake_y            = 0.0
        self._sparks: list[dict] = []
        # ── 剪贴板监控 ──
        from src.clipboard_store import load_clipboard_history, save_clipboard_history
        self._clipboard_items: list[dict] = load_clipboard_history()
        self._clipboard_ignore_next = False
        self._clipboard_win = None
        cb = QApplication.clipboard()
        cb.dataChanged.connect(self._on_clipboard_changed)

        # ── 提醒·番茄钟模块(P1:快捷倒计时)──
        self.countdowns       = []   # 多条并存的快捷倒计时:每项 {"cd","float","paused"}
        self.reminder_bubbles = ReminderBubbleManager()
        self.reminder_window  = ReminderWindow()
        self.reminder_window.start_countdown.connect(self._on_start_countdown)
        self.reminder_window.toggle_pause.connect(self._on_toggle_pause)
        self.reminder_window.reset_timer.connect(self._on_reset_countdown)
        self.pomodoro         = PomodoroTimer()
        self.pomodoro_float   = CountdownFloat()   # 番茄钟独立浮窗:可与快捷倒计时并行显示
        self.reminder_window.start_pomodoro.connect(self._on_start_pomodoro)
        self.reminder_window.toggle_pomodoro_pause.connect(self._on_toggle_pomodoro_pause)
        self.reminder_window.reset_pomodoro.connect(self._on_reset_pomodoro)
        _saved_pomo = pomodoro_store.load_pomodoro_config()
        if _saved_pomo:
            self.pomodoro.cfg.update(_saved_pomo)
            self.reminder_window.set_pomodoro_config(self.pomodoro.cfg)
        self._focus_encourage_left  = 0
        self._focus_encourage_timer = 0.0

        # ── 休息提醒模块 ──
        self.rest_reminder = RestReminderCore()
        _saved_rest = rest_reminder_store.load_rest_reminder_config()
        if _saved_rest:
            self.rest_reminder.cfg.update(_saved_rest)
            if not _saved_rest.get("enabled", True):
                self.rest_reminder.enabled = False
        self._rest_bubble: RestReminderBubble | None = None
        self._rest_overlay: GuidedRestOverlay | None = None

        self.input_state = InputState()

        self.monitor = InputMonitor()
        # 加载无眼底图（用于 idle 状态眼睛跟随），预缩放到 PET_SIZE
        # 优先从 idle_noeyes.pak 读取，回退到散装 PNG
        from PyQt5.QtGui import QPixmap
        from PyQt5.QtCore import QByteArray as _QBA
        _base_dir  = sys._MEIPASS if getattr(sys, "frozen", False) else os.path.dirname(os.path.abspath(__file__))
        _anim_dir  = os.path.join(_base_dir, "assets", "animations")
        _raw = QPixmap()
        _pak_path  = os.path.join(_anim_dir, "idle_noeyes.pak")
        _png_path  = os.path.join(_anim_dir, "idle_noeyes_0000.png")
        if os.path.exists(_pak_path):
            try:
                from src.pak_loader import open_pak, read_frame_bytes as _rfb
                _zf   = open_pak(_pak_path)
                _data = _rfb(_zf, 0)
                _zf.close()
                if _data:
                    _raw.loadFromData(_QBA(_data), "PNG")
            except Exception:
                pass
        if _raw.isNull() and os.path.exists(_png_path):
            _raw = QPixmap(_png_path)
        if not _raw.isNull():
            _dpr = QApplication.primaryScreen().devicePixelRatio()
            _ds = int(PET_SIZE * _dpr)
            self._idle_noeyes_px = _raw.scaled(
                _ds, _ds, Qt.KeepAspectRatio, Qt.SmoothTransformation
            )
            self._idle_noeyes_px.setDevicePixelRatio(_dpr)
        else:
            self._idle_noeyes_px = None
        self._face_scale = PET_SIZE / 1024.0
        self._connect_input_signals()
        self.monitor.start()

        screen = QApplication.primaryScreen().geometry()
        self._pet_x = float(screen.width()  - PET_SIZE - 194)
        self._pet_y = float(screen.height() - PET_SIZE - 182)
        self._sync_window_pos()

        # ── 视线跟踪 ──────────────────────────────────────────────────
        self._gaze_x = self._pet_x + PET_SIZE / 2
        self._gaze_y = self._pet_y + PET_SIZE / 2
        self._gaze_smooth_x = 0.0
        self._gaze_smooth_y = 0.0




        # ── 打字抖动效果 ──────────────────────────────────────────────
        # _typing_anim_timer > 0 时宠物处于"打字忙碌"视觉状态
        self._typing_anim_timer  = 0.0
        self._typing_bob_phase   = 0.0   # 上下抖动相位（mod 2π 循环）
        self._typing_sway_phase  = 0.0   # 左右摇摆相位（与 bob 错开频率）
        self._typing_bob_amp     = 0.0   # 上下抖动振幅（独立变量，弹簧衰减）
        self._typing_sway_amp    = 0.0   # 左右摇摆振幅
        self._typing_squish      = 1.0   # 当前挤压比例
        self._typing_squish_tgt  = 1.0

        # ── 键盘连击效果（combo）───────────────────────────────────
        self._combo_count        = 0     # 当前连击数
        self._combo_timer        = 0.0   # 连击超时倒计时（无输入则衰减）
        self._combo_display      = 0.0   # 连击显示强度（0~1，驱动视觉）
        self._combo_last_count   = 0     # 上一次显示过的连击数（用于触发动画）
        self._combo_burst        = 0.0   # 连击爆发动画强度（破里程碑时短暂高亮）
        self._COMBO_TIMEOUT      = 1.2   # 连击超时秒数

        # ── 鼠标点击特效（粒子爆发 + 果冻挤压 + 波纹）─────────────
        self._click_anim_timer   = 0.0
        self._click_flash        = 0.0   # 0~1 亮度叠加（保留兼容）
        self._click_particles: list[dict] = []   # 点击粒子爆发
        self._click_ripples: list[dict] = []     # 点击波纹扩散
        self._click_squash       = 1.0   # 点击挤压系数 (1.0=正常, <1.0=压扁)
        self._click_squash_vel   = 0.0   # 挤压弹簧速度
        self._click_combo        = 0     # 短期连击计数（用于特效升级）
        self._click_combo_timer  = 0.0   # 连击窗口计时

        # ── 滚轮特效（上滚=拉伸，下滚=压缩，累积无抽搐）────────────
        self._scroll_stretch     = 1.0   # 当前纵向缩放 (1.0=正常, >1=拉伸, <1=压缩)
        self._scroll_stretch_vel = 0.0   # 弹簧速度
        self._scroll_target      = 1.0   # 累积目标值（每次滚轮事件累加，弹簧平滑追赶）
        self._scroll_offset_y    = 0.0   # Y 偏移（拉伸时微上移，压缩时微下沉）
        self._scroll_particles: list[dict] = []  # 滚轮粒子

        # ── 右键惊吓特效 ───────────────────────────────────────────
        self._right_effect_timer  = 0.0   # 右键惊吓计时器
        self._right_stretch       = 1.0   # 水平拉伸值
        self._right_stretch_vel   = 0.0   # 拉伸弹簧速度
        self._right_particles: list[dict] = []  # 右键粒子

        # ── 左键变大特效 ───────────────────────────────────────────
        self._left_click_scale     = 1.0   # 统一缩放（左键变大）
        self._left_click_scale_vel = 0.0   # 缩放弹簧速度

        # ── 拖拽 & 物理 ────────────────────────────────────────────────
        self._dragging       = False
        self._drag_offset    = QPoint()
        self._drag_start_time= 0.0
        self._throw_vx       = 0.0
        self._throw_vy       = 0.0
        self._is_thrown      = False
        self._is_falling     = False
        self._current_rotation   = 0.0
        self._target_rotation    = 0.0
        self._drag_history: list[tuple[float, float, float]] = []
        self._drag_from_physics  = False
        self._land_squash        = 1.0
        self._land_squash_timer  = 0.0

        # ── 吸附系统 ────────────────────────────────────────────────
        self._dpr = QApplication.primaryScreen().devicePixelRatio()
        self._snap_system = SnapSystem(dpr=self._dpr, pet_size=PET_SIZE)
        self._is_snapped       = False
        self._snap_target_type = ""
        self._snap_target_hwnd: int | None = None
        self._cling_press_pos = None  # 吸附状态下记录点击位置
        self._SNAP_DISTANCE    = 50

        self._opacity_pct    = 100
        self._auto_walk_timer= random.uniform(20.0, 40.0)
        self._last_action_time = time.time()
        self._last_time      = time.time()
        self._save_timer     = 0.0
        # self._dialogue_timer = random.uniform(15.0, 35.0)  # 已删除：不再自动说话

        # ── 睡眠/唤醒（硬规则：5 分钟无动作 → 睡，有动作 → 醒）──
        self._activity_sleeping = False
        self._sleep_idle_threshold = 300.0  # 默认 5 分钟
        self._wake_cooldown = 0.0           # 唤醒后冷却

        # ── 活动缓冲 → 定期活动总结 ──
        self._activity_buffer = ActivityBuffer()
        self._activity_summary_timer = 0.0      # 距下次总结的倒计时（仅活跃时递减）
        self._activity_summary_interval = 600.0  # 默认每 10 活跃分钟
        self._activity_summary_active = 0.0      # 本次缓冲段累积活跃秒数
        self._summary_waiting = False
        self._pending_summary = None             # (summary, error, duration_note, snap) 跨线程传递

        # ── 分层历史记忆 ──
        self._compact_threshold = 10
        self._history_store = HistoryStateStore(compact_threshold=self._compact_threshold)
        self.chat_svc.history_store = self._history_store  # 注入引用供知识中心访问
        # 注入 LLM 压缩回调（事件驱动，在 add_entry 时触发）
        self._history_store.set_llm_compact_callback(self._on_history_llm_compact)

        # ── 大脑思考（每 ~60s，带分层历史上下文）──────────────
        self._brain_timer = 0.0
        self._brain_interval = 300.0
        self._brain_enabled = True
        self._brain_waiting = False
        self._last_brain_tick_time = time.time()
        self._last_chat_time = time.time()
        self._last_perception_text = ""
        self._pending_events: list[str] = []
        self._prev_level = self.state.level

        # ── 感知日志 ────────────────────────────────────────────
        # ── 活跃窗口观测（保留用于即时感知）───────────────────────
        self._activity_observer = ActivityObserver()
        self._perception = PerceptionCollector()

        self._loop = QTimer(self)
        self._loop.timeout.connect(self._tick)
        self._loop.start(1000 // FPS)

        # 面板功能已迁移至托盘菜单，不再使用 StatusPanel
        # 加载大脑配置
        self._load_brain_config()

        self._setup_tray()

        # ── 窗口置顶管理器（PowerToys Always On Top 移植）─────────
        self._pinner = WindowPinner(parent=self)
        self._pinner.set_own_hwnd(int(self.winId()))
        self._pinner.pinned.connect(self._on_window_pinned)
        self._pinner.unpinned.connect(self._on_window_unpinned)
        self._pinner.hotkey_toggle_triggered.connect(self._pinner.toggle_pin_for_foreground)

        # 已删除启动见面话

        self.show()

    # ── 输入信号连接 ──────────────────────────────────────────────────
    def _connect_input_signals(self):
        m = self.monitor
        m.mouse_moved.connect(self._on_mouse_global_move)
        m.mouse_pressed.connect(self._on_mouse_global_press)
        m.mouse_released.connect(self._on_mouse_global_release)
        m.mouse_scrolled.connect(self._on_mouse_scrolled)
        m.key_pressed.connect(self._on_key_global_press)

    def _on_mouse_global_move(self, x: int, y: int):
        self.input_state.on_mouse_move(x, y)
        self._activity_observer.on_input()  # 更新活动时间
        lx = x / self._dpr
        ly = y / self._dpr
        self._prev_mouse_x = lx
        self._gaze_x = lx
        self._gaze_y = ly


    def _on_mouse_global_press(self, btn: str):
        self.input_state.on_mouse_press(btn)
        was_idle = self._activity_observer.on_input()
        if was_idle and not self.state.is_sleeping:
            self._pending_events.append("user_returned")
        self._activity_buffer.add("clicking", "点击鼠标")
        self._activity_summary_active += 0.5
        if not self._dragging and not self.state.is_sleeping and not self._is_snapped:
            if btn == "left":
                self._click_anim_timer = 0.35
                # ── 点击连击计数 ──────────────────────────────────
                self._click_combo += 1
                self._click_combo_timer = 0.45
                # ── 粒子爆发 ──────────────────────────────────────
                self._spawn_click_particles(self._click_combo)
                # ── 波纹扩散 ──────────────────────────────────────
                self._spawn_click_ripple(self._click_combo)
                # ── 变大特效（左键专属）────────────────────────────
                grow_power = min(1.30, 1.10 + self._click_combo * 0.015)
                self._left_click_scale = grow_power
                self._left_click_scale_vel = (grow_power - 1.0) * 6.0
                # ── 果冻挤压（保留，减弱）──────────────────────────
                squash_power = min(0.50, 0.12 + self._click_combo * 0.03)
                self._click_squash = 1.0 - squash_power
                self._click_squash_vel = -squash_power * 8.0
                # ── 快速连点时（>=3次/秒）不说话 ────────────────────
                if not self.input_state.is_rapid_clicking and random.random() < 0.18:
                    txt = self._focus_quip() if self._pomodoro_focusing() else _pick("clicking")
                    if txt:
                        self._say(txt, trigger_anim=False)
            elif btn == "right":
                # ── 右键轻颤特效 ──────────────────────────────────
                self._trigger_right_click_effect()

    def _on_mouse_global_release(self, btn: str):
        self.input_state.on_mouse_release(btn)

    def _on_mouse_scrolled(self, dy: int):
        """全局滚轮：上滚(>0)=拉伸，下滚(<0)=压缩。"""
        if self.state.is_sleeping or self._dragging or self._is_thrown                 or self._is_falling or self._is_snapped:
            return
        if dy > 0:
            self._trigger_scroll_up_effect()
        elif dy < 0:
            self._trigger_scroll_down_effect()

    def _on_key_global_press(self, key: str):
        self.input_state.on_key_press(key)
        # 喂入活动观测器
        was_idle = self._activity_observer.on_input(key)
        # 累积打字内容到活动缓冲区（供 LLM 总结时参考具体内容）
        self._activity_buffer.feed_text(key)
        if was_idle and not self.state.is_sleeping:
            self._pending_events.append("user_returned")
        # 喂入活动缓冲区（供 LLM 总结）
        intensity = self.input_state.typing_intensity
        if intensity != "idle":
            self._activity_buffer.add("typing", "打字")
            self._activity_summary_active += 1.0  # 粗略累积
        if self.state.is_sleeping or self._dragging or self._is_snapped:
            return

        intensity = self.input_state.typing_intensity
        # NOTE: timer 仅作为"最后一次按键后保持动画"的短窗口，停止打字后快速进入衰减。
        if intensity == "intense":
            self._typing_anim_timer = 0.8
        elif intensity == "normal":
            self._typing_anim_timer = 0.6
        elif intensity == "light":
            self._typing_anim_timer = 0.4

        # NOTE: 每次按键触发一次横向挤压脉冲，强度随打字速度分级 + 连击加成。
        # _typing_squish_tgt 是目标值，在 _update_input_effects 中弹簧插值回 1.0。
        combo_squish = 1.0 + min(0.6, self._combo_count * 0.012)  # 连击越高挤得越扁，最高 1.6x
        if intensity == "intense":
            self._typing_squish_tgt = 1.0 - (0.08 * combo_squish)
        elif intensity == "normal":
            self._typing_squish_tgt = 1.0 - (0.05 * combo_squish)
        elif intensity == "light":
            self._typing_squish_tgt = 1.0 - (0.03 * combo_squish)

        # ── 键盘连击效果（仅统计字符键：字母、数字、符号）─────────────
        # 功能键格式为 "Key.xxx" 或长度 > 1，不统计入 combo
        if len(key) == 1 and not key.startswith("Key."):
            self._combo_count += 1
            self._combo_timer = self._COMBO_TIMEOUT
            self._combo_display = 1.0
            # 里程碑爆发：每个节点都炸一次
            _milestones = [10, 20, 30, 40, 50, 60, 75, 100]
            if self._combo_count in _milestones:
                self._combo_burst = 1.0
                self._combo_last_count = self._combo_count
                # 屏幕震动：越高越猛
                self._shake_intensity = min(12.0, 4.0 + self._combo_count * 0.08)
                # 粒子爆发
                self._spawn_sparks(self._combo_count)
            # 每次按键也产少量火星，维持打击感（连击数低时也有反馈）
            elif self._combo_count >= 3 and random.random() < 0.4:
                self._spawn_sparks(min(3, self._combo_count // 5))

        # 连击期间不说话，避免消息和 combo 数字重叠遮挡
        # 连击结束后由 _update_input_effects 统一触发夸赞


    # ── 主循环 ────────────────────────────────────────────────────────
    def _tick(self):
        now = time.time()
        dt  = min(now - self._last_time, 0.05)
        self._last_time = now

        now_dt = datetime.now()
        act_snap = self._activity_observer.snapshot()
        self.state.update(
            dt,
            hour=now_dt.hour,
            idle_seconds=act_snap.idle_seconds,
            continuous_work_min=act_snap.active_duration_min,
            is_owner_active=(act_snap.idle_seconds < 60),
        )

        # ── 睡眠/唤醒（硬规则：5 分钟无动作 → 睡，有动作 → 醒）──
        self._tick_sleep_wake(dt, now)

        renderer_busy = (
            hasattr(self.renderer, '_action') and (
                self.renderer._action in getattr(self.renderer, 'ONESHOT_ALL', set()) or
                getattr(self.renderer, '_frozen_sleep', False) or
                getattr(self.renderer, '_frozen_stay', False) or
                bool(getattr(self.renderer, '_pending', []))
            )
        )
        animator_blocked = (renderer_busy or self._dragging or self._is_snapped
                            or self._pomodoro_focusing())   # 专注时停掉自动动作调度,保持埋头
        if not animator_blocked:
            self.animator.update(dt, self.state)

        # ── 睡眠状态同步：animator 自动触发睡眠时同步驱动渲染器 ──────
        if (self.state.is_sleeping
                and not getattr(self.renderer, '_frozen_sleep', False)
                and getattr(self.renderer, '_action', '') not in ('sleep', 'wake')
                and 'wake' not in getattr(self.renderer, '_pending', [])):
            self.renderer.trigger("sleep")

        self._update_gaze(dt)
        self._update_input_effects(dt)   # ← 键鼠视觉效果更新

        # ── 休息提醒更新 ──
        if not self._pomodoro_focusing() and not self.state.is_sleeping:
            event = self.rest_reminder.update(dt, self._activity_observer.idle_seconds)
            if event == RestReminderEvent.TIME_TO_REST:
                self._on_rest_reminder_trigger()
            elif event == RestReminderEvent.REST_COMPLETED:
                self._on_rest_completed()
            if (self.rest_reminder.state == RestReminderState.RESTING
                    and self._rest_overlay is not None):
                self._rest_overlay.set_progress(
                    self.rest_reminder.get_rest_remaining(),
                    self.rest_reminder.get_current_tip(),
                )

        self._tick_physics(dt)
        self._tick_land_squash(dt)
        if not self._is_thrown and not self._is_falling:
            self._clamp_to_screen()
        self._tick_snap_follow()
        self._tick_auto_walk(dt)
        self._apply_walk_movement()
        self._sync_window_pos()
        self._tick_foreground(dt)
        self._restack_above_pet()
        self._tick_pinner()

        if hasattr(self.renderer, 'update'):
            action_str = (
                getattr(self.animator, "get_action_str", lambda a: "idle")(self.state.current_action)
                if hasattr(self.animator, "get_action_str")
                else str(self.state.current_action).lower().replace("petaction.", "")
            )
            self.renderer.update(dt, action_str)

        # 状态面板已移除 — 托盘菜单根据需要自行读取 state

        self._tick_dialogue(dt)
        self._tick_activity_summary(dt)
        self._tick_brain(dt)

        self._save_timer += dt
        if self._save_timer >= SAVE_EVERY:
            self._save_timer = 0.0
            self.state.total_keystrokes   = max(self.state.total_keystrokes,   self.input_state.today_keystrokes)
            self.state.total_mouse_clicks = max(self.state.total_mouse_clicks, self.input_state.today_mouse_clicks)
            # 追踪升级事件
            old_level = self._prev_level
            self.state.save()
            if self.state.level > old_level:
                self._prev_level = self.state.level
                self._pending_events.append("level_up")
            # 游戏系统：记录在线时长
            self.game.record_action("online", int(self.input_state.session_minutes))
            self.game.save()
            self._save_history_state()

        self.update()

    # ── 键鼠视觉效果更新 ─────────────────────────────────────────────
    _TWO_PI = math.pi * 2.0

    def _update_input_effects(self, dt: float):
        # 打字动画计时器衰减
        if self._typing_anim_timer > 0:
            self._typing_anim_timer -= dt

        # ── 相位推进（始终循环，不断积累）+ 振幅弹簧驱动 ──
        if self._typing_anim_timer > 0:
            # 打字进行中：相位持续推进，振幅弹簧逼近目标值
            intensity = self.input_state.typing_intensity
            bob_speed = {"intense": 18.0, "normal": 12.0, "light": 8.0}.get(intensity, 8.0)
            sway_speed = {"intense": 11.0, "normal": 7.5, "light": 5.0}.get(intensity, 5.0)
            self._typing_bob_phase = (self._typing_bob_phase + dt * bob_speed) % self._TWO_PI
            self._typing_sway_phase = (self._typing_sway_phase + dt * sway_speed) % self._TWO_PI
            # 振幅快速趋近目标值
            # 连击加成：高连击时抖动更猛
            combo_boost = 1.0 + min(1.5, self._combo_count * 0.02)  # 最高 2.5x
            bob_tgt = {"intense": 3.0, "normal": 1.8, "light": 1.0}.get(intensity, 1.0) * combo_boost
            sway_tgt = {"intense": 2.5, "normal": 1.5, "light": 0.8}.get(intensity, 0.8) * combo_boost
            self._typing_bob_amp = lerp_to(self._typing_bob_amp, bob_tgt, 10.0, dt)
            self._typing_sway_amp = lerp_to(self._typing_sway_amp, sway_tgt, 10.0, dt)
        else:
            # 停止打字：相位冻结，振幅快速衰减到 0
            self._typing_bob_amp = lerp_to(self._typing_bob_amp, 0.0, 12.0, dt)
            self._typing_sway_amp = lerp_to(self._typing_sway_amp, 0.0, 12.0, dt)
            if self._typing_bob_amp < 0.01:
                self._typing_bob_amp = 0.0
                self._typing_bob_phase = 0.0
            if self._typing_sway_amp < 0.01:
                self._typing_sway_amp = 0.0
                self._typing_sway_phase = 0.0

        # ── 打字横向挤压弹簧（_typing_squish → _typing_squish_tgt）──
        # 每次按键把 tgt 设为 <1.0（挤扁），然后 tgt 快速弹回 1.0，
        # squish 用较慢的弹簧追 tgt，产生"按下→弹回"的果冻效果。
        self._typing_squish_tgt = lerp_to(self._typing_squish_tgt, 1.0, 15.0, dt)
        self._typing_squish = lerp_to(self._typing_squish, self._typing_squish_tgt, 10.0, dt)
        if abs(self._typing_squish - 1.0) < 0.002:
            self._typing_squish = 1.0

        # 鼠标点击闪烁衰减
        if self._click_anim_timer > 0:
            self._click_anim_timer -= dt
            self._click_flash = self._click_anim_timer / 0.35
        else:
            self._click_flash = 0.0

        # ── 键盘连击效果衰减 ────────────────────────────────────
        if self._combo_timer > 0:
            self._combo_timer -= dt
            if self._combo_timer <= 0:
                # 超时：连击断掉，触发一条随机夸赞消息
                ended_combo = self._combo_count
                self._combo_last_count = ended_combo  # 保留用于渐隐显示
                self._combo_count = 0
                self._combo_timer = 0.0
                # 连击数 >= 8 才触发夸赞，避免太频繁
                if ended_combo >= 8 and not self.state.is_sleeping:
                    self._combo_praise(ended_combo)
        # 连击显示强度：有连击时保持可见，停止输入后渐隐
        if self._combo_count > 0 and self._combo_timer > 0:
            self._combo_display = 1.0
        else:
            self._combo_display *= max(0.0, 1.0 - dt * 6.0)
            if self._combo_display < 0.01:
                self._combo_display = 0.0
        # 连击里程碑爆发衰减
        if self._combo_burst > 0:
            self._combo_burst = max(0.0, self._combo_burst - dt * 3.0)

        # ── 屏幕震动衰减 ──────────────────────────────────────
        if self._shake_intensity > 0.01:
            self._shake_intensity *= max(0.0, 1.0 - dt * 8.0)
            # 随机抖动方向（每帧变化）
            import random as _rnd
            self._shake_x = (_rnd.random() - 0.5) * self._shake_intensity * 2.0
            self._shake_y = (_rnd.random() - 0.5) * self._shake_intensity * 2.0
        else:
            self._shake_intensity = 0.0
            self._shake_x = 0.0
            self._shake_y = 0.0

        # ── 粒子更新（键盘火花） ──────────────────────────────────
        self._sparks = tick_particles(self._sparks, dt, gravity=120.0)

        # ── 点击粒子更新 ────────────────────────────────────────
        self._click_particles = tick_particles(self._click_particles, dt, gravity=80.0)

        # ── 点击波纹更新 ────────────────────────────────────────
        for cr in self._click_ripples:
            cr["life"] -= dt
            progress = 1.0 - cr["life"] / max(cr["max_life"], 0.001)
            cr["radius"] = PET_SIZE * 0.08 + (cr["max_radius"] - PET_SIZE * 0.08) * min(1.0, progress * 2.5)
        self._click_ripples = [r for r in self._click_ripples if r["life"] > 0]

        # ── 点击挤压弹簧 ────────────────────────────────────────
        # 弹簧物理：squash 过冲到 >1.0（拉长）再回弹到 1.0
        self._click_squash, self._click_squash_vel = spring_tick(
            self._click_squash, self._click_squash_vel, 1.0, 18.0, 6.0, dt)
        if spring_converged(self._click_squash, self._click_squash_vel, 1.0, 0.005, 0.01):
            self._click_squash, self._click_squash_vel = 1.0, 0.0

        # ── 连击窗口衰减 ────────────────────────────────────────
        if self._click_combo_timer > 0:
            self._click_combo_timer -= dt
            if self._click_combo_timer <= 0:
                self._click_combo = 0

        # ── 滚轮特效：累积拉伸/压缩 + 弹簧平滑 ──────────────
        # 目标值自然衰减回 1.0（无输入时缓慢恢复原状）
        self._scroll_target = lerp_to(self._scroll_target, 1.0, 2.5, dt)
        if abs(self._scroll_target - 1.0) < 0.0005:
            self._scroll_target = 1.0

        # 弹簧物理：当前值平滑追赶累积目标
        self._scroll_stretch, self._scroll_stretch_vel = spring_tick(
            self._scroll_stretch, self._scroll_stretch_vel, self._scroll_target, 7.0, 3.5, dt)
        # 完全收敛时归位，避免微小残值
        if (spring_converged(self._scroll_stretch, self._scroll_stretch_vel, 1.0, 0.001, 0.01)
                and abs(self._scroll_target - 1.0) < 0.001):
            self._scroll_stretch = 1.0
            self._scroll_stretch_vel = 0.0

        # Y 偏移：拉伸时微上移（轻盈感），压缩时微下沉（重量感）
        if abs(self._scroll_stretch - 1.0) > 0.005:
            target_oy = (1.0 - self._scroll_stretch) * PET_SIZE * 0.10
            self._scroll_offset_y = lerp_to(self._scroll_offset_y, target_oy, 10.0, dt)
        elif abs(self._scroll_offset_y) > 0.1:
            self._scroll_offset_y = lerp_to(self._scroll_offset_y, 0.0, 10.0, dt)
        else:
            self._scroll_offset_y = 0.0

        # 滚轮粒子更新
        self._scroll_particles = tick_particles(
            self._scroll_particles, dt, gravity=100.0, max_count=60)

        # ── 右键惊吓特效衰减 ────────────────────────────────
        if self._right_effect_timer > 0.0:
            self._right_effect_timer -= dt
            self._right_stretch, self._right_stretch_vel = spring_tick(
                self._right_stretch, self._right_stretch_vel, 1.0, 20.0, 7.0, dt)
            if self._right_effect_timer <= 0.0:
                self._right_stretch = 1.0
                self._right_stretch_vel = 0.0
                self._right_effect_timer = 0.0

        # 右键粒子更新
        self._right_particles = tick_particles(self._right_particles, dt, gravity=60.0)

        # ── 左键变大弹簧物理 ────────────────────────────────
        if self._left_click_scale != 1.0:
            self._left_click_scale, self._left_click_scale_vel = spring_tick(
                self._left_click_scale, self._left_click_scale_vel, 1.0, 14.0, 5.0, dt)
            if spring_converged(self._left_click_scale, self._left_click_scale_vel, 1.0, 0.003, 0.02):
                self._left_click_scale = 1.0
                self._left_click_scale_vel = 0.0

    def _apply_walk_movement(self):
        if (hasattr(self.renderer, '_action') and self.renderer._action == "walk"):
            # 根据当前动作决定移动方向
            if self.state.current_action == PetAction.WALK_LEFT:
                self._pet_x -= 1.2
            elif self.state.current_action == PetAction.WALK_RIGHT:
                self._pet_x += 1.2

    def _tick_auto_walk(self, dt: float):
        if self.state.is_sleeping or self._is_thrown or self._is_falling \
                or self._dragging or self._is_snapped or self._pomodoro_focusing():
            return
        if hasattr(self.renderer, '_action') and \
           self.renderer._action in getattr(self.renderer, 'ONESHOT_ALL', set()):
            self._auto_walk_timer = random.uniform(20.0, 40.0)
            return
        if hasattr(self.renderer, '_pending') and self.renderer._pending:
            return
        self._auto_walk_timer -= dt
        if self._auto_walk_timer <= 0:
            self._auto_walk_timer = random.uniform(20.0, 45.0)
            # 根据位置决定行走方向：靠近左边往左，靠近右边往右
            screen = QApplication.primaryScreen().geometry()
            screen_center_x = screen.width() / 2
            pet_center_x = self._pet_x + PET_SIZE / 2
            if pet_center_x < screen_center_x:
                # 靠近左边，往左走
                self.state.current_action = PetAction.WALK_LEFT
                self.animator.facing = -1
                self.animator.walk_direction = -1
            else:
                # 靠近右边，往右走
                self.state.current_action = PetAction.WALK_RIGHT
                self.animator.facing = 1
                self.animator.walk_direction = 1
            self.renderer.trigger("walk")

    # ── 物理系统 ─────────────────────────────────────────────────────
    _GRAVITY     = 1200.0
    _THROW_MIN   = 250.0
    _BOUNCE      = 0.35
    _WALL_BOUNCE = 0.5

    def _tick_physics(self, dt: float):
        rot_diff = self._target_rotation - self._current_rotation
        if abs(rot_diff) > 0.01:
            self._current_rotation += rot_diff * min(1.0, dt * 8.0)
        else:
            self._current_rotation = self._target_rotation

        if not self._is_thrown and not self._is_falling:
            return

        self._throw_vy += self._GRAVITY * dt
        self._pet_x    += self._throw_vx * dt
        self._pet_y    += self._throw_vy * dt

        if self._is_thrown:
            speed = (self._throw_vx**2 + self._throw_vy**2)**0.5
            if speed > 50:
                self._target_rotation = math.atan2(self._throw_vy, self._throw_vx) * 0.3

        screen = QApplication.primaryScreen().geometry()
        sw, sh = float(screen.width()), float(screen.height())

        # NOTE: _pet_y 最小值为 PET_WINDOW_MARGIN(20)，确保窗口上边缘不超出屏幕
        if self._pet_y < PET_WINDOW_MARGIN:
            self._pet_y = float(PET_WINDOW_MARGIN)
            self._throw_vy = abs(self._throw_vy) * self._WALL_BOUNCE
        if self._pet_x < PET_WINDOW_MARGIN:
            self._pet_x = float(PET_WINDOW_MARGIN)
            self._throw_vx = abs(self._throw_vx) * self._WALL_BOUNCE
        if self._pet_x > sw - PET_SIZE - PET_WINDOW_MARGIN:
            self._pet_x = sw - PET_SIZE - PET_WINDOW_MARGIN
            self._throw_vx = -abs(self._throw_vx) * self._WALL_BOUNCE

        ground = sh - PET_SIZE - 40
        if self._pet_y >= ground:
            self._pet_y = ground
            if abs(self._throw_vy) > 120:
                self._throw_vy = -self._throw_vy * self._BOUNCE
                self._throw_vx *= 0.6
            else:
                self._land()

    def _land(self):
        self._is_thrown = self._is_falling = False
        self._throw_vx = self._throw_vy = 0.0
        self._target_rotation = self._current_rotation = 0.0
        self._land_squash = 0.55
        self._land_squash_timer = 0.8
        self.state.current_action = PetAction.IDLE
        self._say(_pick("land"), trigger_anim=False)

    def _tick_land_squash(self, dt: float):
        if self._land_squash_timer > 0:
            self._land_squash_timer -= dt
            self._land_squash += (1.0 - self._land_squash) * dt * 6.0
            if self._land_squash_timer <= 0:
                self._land_squash = 1.0

    def _calc_throw_velocity(self) -> tuple[float, float]:
        now    = time.time()
        recent = [(t, x, y) for t, x, y in self._drag_history if now - t < 0.08]
        if len(recent) < 2:
            return 0.0, 0.0
        t0, x0, y0 = recent[0]
        t1, x1, y1 = recent[-1]
        elapsed = t1 - t0
        if elapsed < 0.001:
            return 0.0, 0.0
        return (x1 - x0) / elapsed, (y1 - y0) / elapsed

    # ── 视线跟踪 ─────────────────────────────────────────────────────
    def _update_gaze(self, dt: float):
        pet_cx = self._pet_x + PET_SIZE / 2
        pet_cy = self._pet_y + PET_SIZE / 2
        raw_dx = self._gaze_x - pet_cx
        raw_dy = self._gaze_y - pet_cy
        dist   = (raw_dx**2 + raw_dy**2)**0.5 + 0.001
        max_gaze = 30.0
        gaze_dx  = (raw_dx / dist) * min(dist * 0.20, max_gaze)
        gaze_dy  = (raw_dy / dist) * min(dist * 0.14, max_gaze * 0.6)
        alpha = 1.0 - 0.82 ** (dt * 60)
        self._gaze_smooth_x += (gaze_dx - self._gaze_smooth_x) * alpha
        self._gaze_smooth_y += (gaze_dy - self._gaze_smooth_y) * alpha

    def _clamp_to_screen(self):
        screen = QApplication.primaryScreen().geometry()
        min_x, max_x = float(PET_WINDOW_MARGIN), float(screen.width() - PET_SIZE - PET_WINDOW_MARGIN)
        # NOTE: min_y 使用 PET_WINDOW_MARGIN 而非 0，确保窗口上边缘不超出屏幕顶部
        min_y, max_y = float(PET_WINDOW_MARGIN), float(screen.height() - PET_SIZE - 40)
        is_walking = (hasattr(self.renderer, '_action') and
                      self.renderer._action == "walk")
        if self._pet_x < min_x:
            self._pet_x = min_x
            if is_walking:
                self._auto_walk_timer = random.uniform(20.0, 40.0)
        if self._pet_x > max_x:
            self._pet_x = max_x
            if is_walking:
                self._auto_walk_timer = random.uniform(20.0, 40.0)
        self._pet_y = max(min_y, min(self._pet_y, max_y))

    def _sync_window_pos(self):
        self.move(int(self._pet_x) - 20 + int(self._shake_x),
                  int(self._pet_y) - 20 + int(self._shake_y))

    def _tick_snap_follow(self):
        """吸附后跟随窗口移动，或检测窗口关闭后脱离吸附。"""
        if not self._is_snapped:
            return
        if self._snap_target_hwnd is None:
            # 屏幕边缘吸附：不需要跟随，但 clamp 保证不超出屏幕
            screen = QApplication.primaryScreen().geometry()
            self._clamp_to_screen()
            return
        # 窗口吸附：跟踪目标窗口位置
        rect = self._snap_system.get_window_rect(self._snap_target_hwnd)
        if rect is None:
            # 窗口已关闭/最小化/不可见 → 脱离吸附，回到右下角
            self._is_snapped = False
            self._snap_target_type = ""
            self._snap_target_hwnd = None
            screen = QApplication.primaryScreen().geometry()
            self._pet_x = float(screen.width() - PET_SIZE - 194)
            self._pet_y = float(screen.height() - PET_SIZE - 182)
            self.state.current_action = PetAction.IDLE
            return
        left, top, right, bottom = rect
        ww = right - left
        wh = bottom - top
        if ww < 100 or wh < 100:
            # 窗口变得太小 → 脱离吸附，回到右下角
            self._is_snapped = False
            self._snap_target_type = ""
            self._snap_target_hwnd = None
            screen = QApplication.primaryScreen().geometry()
            self._pet_x = float(screen.width() - PET_SIZE - 194)
            self._pet_y = float(screen.height() - PET_SIZE - 182)
            self.state.current_action = PetAction.IDLE
            return
        # 更新吸附位置：截图窗口完全在上方，普通窗口一半一半
        if self._snap_target_type == "preview_top":
            self._pet_y = float(top - int(PET_SIZE * 0.7))
        else:
            self._pet_y = float(top - PET_SIZE / 2)
        self._pet_x = max(float(left), min(float(right) - PET_SIZE, self._pet_x))
        # 确保不完全超出屏幕
        screen = QApplication.primaryScreen().geometry()
        sw, sh = float(screen.width()), float(screen.height())
        min_x, max_x = 0.0, sw - PET_SIZE
        max_y = sh - PET_SIZE - TASKBAR_MARGIN
        self._pet_x = max(min_x, min(max_x, self._pet_x))
        # NOTE: 当窗口上边缘贴近屏幕顶部时，桌宠实际是「趴在屏幕上方」，
        # 此时必须确保完整显示；否则允许部分超出顶部以跟随窗口。
        if top < PET_SIZE * 0.4:
            self._pet_y = max(float(PET_WINDOW_MARGIN), min(max_y, self._pet_y))
        else:
            self._pet_y = min(max_y, self._pet_y)

    # ── 绘制 ─────────────────────────────────────────────────────────
    # ── 拦截 WM_HOTKEY ─────────────────────────────────────────────
    _native_call_count = 0

    def nativeEvent(self, eventType, message):
        """重写 QWidget.nativeEvent，把 WM_HOTKEY 转发给 WindowPinner。"""
        PetWindow._native_call_count += 1
        try:
            ptr = int(message)
        except (TypeError, ValueError):
            return False, 0
        if hasattr(self, '_pinner'):
            if self._pinner.handle_native_event(ptr):
                return True, 0
        # 每 500 次调用打印一次，确认 nativeEvent 在工作
        if PetWindow._native_call_count % 500 == 0:
            print(f"[PetWindow] nativeEvent alive, {PetWindow._native_call_count} calls")
        return False, 0

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        painter.setOpacity(max(0.0, min(1.0, self._opacity_pct / 100.0)))

        cx = 20 + PET_SIZE / 2
        cy = 20 + PET_SIZE / 2

        # ── 从 animator 获取基础 transform ───────────────────────────
        get_tf = getattr(self.animator, "get_transform", None)
        if callable(get_tf):
            try:
                transform = get_tf()
            except Exception:
                transform = {}
        else:
            base_squash = self._land_squash if self._land_squash_timer > 0 \
                          else getattr(self.animator, "squash", 1.0)
            # 点击挤压叠加：squash < 1 时压扁，> 1 时拉长（弹簧过冲）
            click_sx = self._click_squash
            click_sy = 1.0 + (1.0 - self._click_squash) * 0.6 if self._click_squash < 1.0 else 1.0
            # NOTE: 打字效果通过 transform 数值叠加，与眼睛跟随独立通道、互不干涉。
            # offset_y: 身体上下微颤；cx 偏移: 左右摇摆；scale_x/y: 横向挤压弹跳。
            # 振幅由 _update_input_effects 独立驱动，这里直接读取
            typing_bob = math.sin(self._typing_bob_phase) * self._typing_bob_amp
            typing_sway = math.sin(self._typing_sway_phase) * self._typing_sway_amp

            typing_sx = self._typing_squish
            typing_sy = 1.0 + (1.0 - self._typing_squish) * 0.6 if self._typing_squish < 1.0 else 1.0

            # 左右摇摆直接偏移绘制中心，眼睛会跟着身体一起摇
            cx += typing_sway

            transform = {
                "scale_x":  base_squash * typing_sx * click_sx,
                "scale_y":  (1.0 + (1.0 - base_squash) * 0.5 if base_squash < 1.0 else 1.0) * typing_sy * click_sy,
                "rotation": self._current_rotation,
                "offset_y": typing_bob,
                "facing":   getattr(self.animator, "facing", 1.0),
                "gaze_x":   self._gaze_smooth_x,
                "gaze_y":   self._gaze_smooth_y,
            }

        # ── 物理旋转（仅抛出时） ─────────────────────────────────────
        is_physics = self._is_thrown or self._is_falling
        transform["rotation"] = self._current_rotation if is_physics else 0.0

        # ── 滚轮特效叠加（拉伸/压缩 + 体积守恒）───────────────
        if abs(self._scroll_stretch - 1.0) > 0.002:
            scroll_sy = self._scroll_stretch
            # 体积守恒：纵向拉伸时横向微缩，纵向压缩时横向微胀
            if self._scroll_stretch > 1.0:
                scroll_sx = 1.0 - (self._scroll_stretch - 1.0) * 0.35
            else:
                scroll_sx = 1.0 + (1.0 - self._scroll_stretch) * 0.45
            transform["scale_x"] = transform.get("scale_x", 1.0) * scroll_sx
            transform["scale_y"] = transform.get("scale_y", 1.0) * scroll_sy
        if abs(self._scroll_offset_y) > 0.1:
            transform["offset_y"] = transform.get("offset_y", 0.0) + self._scroll_offset_y

        # ── 右键轻颤特效叠加 ────────────────────────────────────
        if self._right_stretch != 1.0:
            right_sx = self._right_stretch
            right_sy = 1.0 + (1.0 - self._right_stretch) * 0.6 if self._right_stretch > 1.0 else 1.0
            transform["scale_x"] = transform.get("scale_x", 1.0) * right_sx
            transform["scale_y"] = transform.get("scale_y", 1.0) * right_sy

        # ── 左键变大特效叠加（均匀缩放）─────────────────────────
        if self._left_click_scale != 1.0:
            lcs = self._left_click_scale
            transform["scale_x"] = transform.get("scale_x", 1.0) * lcs
            transform["scale_y"] = transform.get("scale_y", 1.0) * lcs

        # ── 安全裁剪：防止多效果叠加后宠物超出窗口或缩到消失 ──
        win_margin = PET_WINDOW_MARGIN / PET_SIZE  # 20 / 210 ≈ 0.095
        max_safe_scale = 1.0 + win_margin * 0.85    # 约 1.08
        min_safe_scale = 1.0 - win_margin * 0.70    # 约 0.93
        transform["scale_x"] = max(min_safe_scale, min(max_safe_scale, transform.get("scale_x", 1.0)))
        transform["scale_y"] = max(min_safe_scale, min(max_safe_scale, transform.get("scale_y", 1.0)))

        # ── 判断是否 idle 状态（需要画眼睛跟随） ────────────────────
        cur_action = getattr(self.renderer, '_action', 'idle')
        frozen_sleep = getattr(self.renderer, '_frozen_sleep', False)

        is_idle = (cur_action == 'idle' and not is_physics
                   and not frozen_sleep and not self.state.is_sleeping)

        if is_idle:
            if self._idle_noeyes_px is not None:
                # 用无眼底图 + 绘制跟随眼睛
                self._draw_idle_with_eyes(painter, cx, cy, transform)
            else:
                # 底图缺失：先渲染 idle 帧再叠加眼睛
                try:
                    self.renderer.draw(painter=painter, cx=cx, cy=cy,
                                       transform=transform, particles=None)
                except Exception:
                    pass
                self._draw_eyes_overlay(painter, cx, cy, transform)
        else:
            try:
                self.renderer.draw(
                    painter=painter,
                    cx=cx, cy=cy,
                    transform=transform,
                    particles=None,
                )
            except Exception:
                pass

        # ── 点击波纹（在宠物下方扩散的半透明环）───────────────
        for cr in self._click_ripples:
            life_ratio = cr["life"] / max(cr["max_life"], 0.001)
            alpha = int(life_ratio * cr["color"].alpha())
            if alpha <= 0:
                continue
            r = int(cr["radius"])
            c = cr["color"]
            ring_color = QColor(c.red(), c.green(), c.blue(), alpha)
            painter.save()
            painter.setRenderHint(QPainter.Antialiasing)
            pen = QPen(ring_color, cr["thickness"])
            painter.setPen(pen)
            painter.setBrush(Qt.NoBrush)
            painter.drawEllipse(int(cx) - r, int(cy) - r, r * 2, r * 2)
            painter.restore()

        # ── 点击粒子爆发（爱心/星星/光点）──────────────────────
        for cp in self._click_particles:
            life_ratio = cp["life"] / max(cp["max_life"], 0.001)
            alpha = int(life_ratio * 240)
            sz = max(1.0, cp["size"] * life_ratio)
            px = int(cx + cp["x"])
            py = int(cy + cp["y"])
            if alpha <= 0 or sz < 0.5:
                continue

            painter.save()
            painter.setRenderHint(QPainter.Antialiasing)
            c = cp["color"]
            brush = QColor(c.red(), c.green(), c.blue(), alpha)
            painter.setBrush(QBrush(brush))

            if cp["type"] == "circle":
                painter.setPen(Qt.NoPen)
                r = int(sz * 0.7)
                painter.drawEllipse(px - r, py - r, r * 2, r * 2)
            elif cp["type"] == "heart":
                painter.setPen(Qt.NoPen)
                painter.translate(px, py)
                painter.rotate(math.degrees(cp["rotation"]))
                path = QPainterPath()
                s = sz * 0.7
                path.moveTo(0, s * 0.30)
                path.cubicTo(-s, -s * 0.50, -s * 0.30, -s, 0, -s * 0.40)
                path.cubicTo(s * 0.30, -s, s, -s * 0.50, 0, s * 0.30)
                painter.drawPath(path)
            elif cp["type"] == "star":
                painter.setPen(QPen(brush.lighter(140), 0.5))
                painter.translate(px, py)
                painter.rotate(math.degrees(cp["rotation"]))
                path = QPainterPath()
                s = sz * 0.8
                for i in range(5):
                    oa = math.pi / 2 + i * math.pi * 2 / 5
                    ia = oa + math.pi / 5
                    v = (math.cos(oa) * s, -math.sin(oa) * s)
                    vi = (math.cos(ia) * s * 0.4, -math.sin(ia) * s * 0.4)
                    if i == 0:
                        path.moveTo(*v)
                    else:
                        path.lineTo(*v)
                    path.lineTo(*vi)
                path.closeSubpath()
                painter.drawPath(path)

            painter.restore()

        # ── 键盘连击计数器（含渐隐阶段） ────────────────────────
        _draw_combo = self._combo_count if self._combo_count >= 3 else (
            self._combo_last_count if self._combo_display > 0.02 else 0)
        if _draw_combo >= 3:
            self._draw_combo_counter(painter, cx, cy)

        # ── 火花粒子 ──────────────────────────────────────────
        for sp in self._sparks:
            life_ratio = max(0.0, sp["life"])
            alpha = int(life_ratio * 220)
            sz = max(1.0, sp["size"] * life_ratio)
            sp_cx = int(cx + sp["x"])
            sp_cy = int(cy + sp["y"])
            # 光点
            painter.save()
            painter.setRenderHint(QPainter.Antialiasing)
            painter.setPen(Qt.NoPen)
            c = sp["color"]
            painter.setBrush(QColor(c.red(), c.green(), c.blue(), alpha))
            r = int(sz)
            painter.drawEllipse(sp_cx - r, sp_cy - r, r * 2, r * 2)
            painter.restore()

        # ── 滚轮粒子 ──────────────────────────────────────────
        for sp in self._scroll_particles:
            life_ratio = sp["life"] / max(sp["max_life"], 0.001)
            alpha = int(life_ratio * 220)
            sz = max(1.0, sp["size"] * life_ratio)
            px = int(cx + sp["x"])
            py = int(cy + sp["y"])
            if alpha <= 0 or sz < 0.5:
                continue
            painter.save()
            painter.setRenderHint(QPainter.Antialiasing)
            c = sp["color"]
            if "rot_speed" in sp:
                # 星形粒子（下滚：旋转的星星）
                painter.translate(px, py)
                painter.rotate(math.degrees(sp.get("rotation", 0)))
                path = QPainterPath()
                s = sz * 0.9
                for i in range(5):
                    oa = math.pi / 2 + i * math.pi * 2 / 5
                    ia = oa + math.pi / 5
                    v = (math.cos(oa) * s, -math.sin(oa) * s)
                    vi = (math.cos(ia) * s * 0.4, -math.sin(ia) * s * 0.4)
                    if i == 0:
                        path.moveTo(*v)
                    else:
                        path.lineTo(*v)
                    path.lineTo(*vi)
                path.closeSubpath()
                painter.setPen(QPen(QColor(c.red(), c.green(), c.blue(), alpha), 0.8))
                painter.setBrush(QColor(c.red(), c.green(), c.blue(), alpha // 2))
                painter.drawPath(path)
            else:
                # 圆形光点（上滚：金色光点）
                painter.setPen(Qt.NoPen)
                painter.setBrush(QColor(c.red(), c.green(), c.blue(), alpha))
                r = int(sz * 0.7)
                painter.drawEllipse(px - r, py - r, r * 2, r * 2)
            painter.restore()

        # ── 右键粒子 ──────────────────────────────────────────
        for rp in self._right_particles:
            life_ratio = rp["life"] / max(rp["max_life"], 0.001)
            alpha = int(life_ratio * 200)
            sz = max(1.0, rp["size"] * life_ratio)
            px = int(cx + rp["x"])
            py = int(cy + rp["y"])
            if alpha <= 0 or sz < 0.5:
                continue
            painter.save()
            painter.setRenderHint(QPainter.Antialiasing)
            c = rp["color"]
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(c.red(), c.green(), c.blue(), alpha))
            r = int(sz * 0.7)
            painter.drawEllipse(px - r, py - r, r * 2, r * 2)
            painter.restore()

        painter.end()

    # ── 键盘连击计数器绘制 ────────────────────────────────────────
    def _draw_combo_counter(self, painter: QPainter, cx: float, cy: float):
        """在宠物上方绘制连击计数器，带缩放和爆发效果。"""
        from PyQt5.QtGui import QPen
        from PyQt5.QtCore import QPointF, QRectF

        combo = self._combo_count if self._combo_count >= 3 else self._combo_last_count
        display = self._combo_display
        burst = self._combo_burst

        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setRenderHint(QPainter.TextAntialiasing)

        # 位置：宠物头顶区域（留足放大后的空间）
        base_y = cy - PET_SIZE * 0.25
        base_x = cx

        # 动态缩放：随连击数增大，范围更炸裂
        scale = 0.6 + min(combo * 0.012, 0.7)  # 0.6 ~ 1.3
        # 爆发时额外放大脉冲（上限 1.6x，确保不超出窗口）
        if burst > 0.01:
            burst_scale = 1.0 + burst * 0.5 * math.sin(burst * math.pi * 2) ** 2
            scale = min(scale * burst_scale, 1.6)
        # 渐隐
        opacity = display * (0.5 + 0.5 * self._combo_timer / self._COMBO_TIMEOUT)

        painter.translate(base_x, base_y)
        painter.scale(scale, scale)
        painter.setOpacity(max(0.0, min(1.0, opacity)))

        # 颜色：随连击数升级，高连击彩虹循环
        if combo >= 40:
            # 彩虹色循环（用时间 + 连击数驱动色相）
            import time as _time
            hue = (_time.time() * 3.0 + combo * 0.05) % 1.0
            color_main = QColor.fromHsvF(hue, 0.95, 1.0)
            color_glow = QColor.fromHsvF((hue + 0.08) % 1.0, 0.9, 1.0)
        elif combo >= 30:
            color_main = QColor("#ff9f00")   # 金橙
            color_glow = QColor("#ff7b00")
        elif combo >= 20:
            color_main = QColor("#ffc107")   # 琥珀金
            color_glow = QColor("#ffa000")
        elif combo >= 10:
            color_main = QColor("#ffd54f")   # 亮金
            color_glow = QColor("#ffc107")
        else:
            color_main = QColor("#ffe082")   # 淡金
            color_glow = QColor("#ffd54f")

        # 爆发时颜色变白
        if burst > 0.3:
            r = int(color_main.red() + (255 - color_main.red()) * burst)
            g = int(color_main.green() + (255 - color_main.green()) * burst)
            b = int(color_main.blue() + (255 - color_main.blue()) * burst)
            color_main = QColor(r, g, b)
            color_glow = QColor(255, 255, 255)

        # ── 爆发时的冲击波圈 ──────────────────────────────────
        if burst > 0.3:
            ring_r = (1.0 - burst) * 60 + burst * 20  # 扩散圈
            ring_alpha = int(burst * 150)
            painter.setPen(QPen(QColor(255, 255, 255, ring_alpha), max(1, 3 * burst)))
            painter.setBrush(Qt.NoBrush)
            painter.drawEllipse(QPointF(0, 0), ring_r, ring_r * 0.6)

        # ── 主数字 ──────────────────────────────────────────────
        num_text = str(combo)
        num_font = QFont()
        num_font.setFamily("Impact")
        num_font.setPixelSize(36)
        num_font.setBold(True)
        num_font.setLetterSpacing(QFont.AbsoluteSpacing, 2)
        painter.setFont(num_font)
        nfm = painter.fontMetrics()
        nw = nfm.horizontalAdvance(num_text)
        nh = nfm.height()

        # 多层光晕阴影
        for ox, oy, r_alpha in [
            (0, 4, 80), (0, -3, 60), (0, 2, 120),
            (-2, 1, 80), (2, 1, 80), (0, 0, 180),
        ]:
            painter.setPen(QColor(0, 0, 0, r_alpha))
            painter.drawText(int(-nw / 2 + ox), int(oy), num_text)

        # 发光底色
        painter.setPen(QColor(color_glow.red(), color_glow.green(),
                              color_glow.blue(), 180))
        for ox, oy in [(-1, 0), (1, 0), (0, -1), (0, 1)]:
            painter.drawText(int(-nw / 2 + ox), int(oy), num_text)

        # 主体颜色
        painter.setPen(color_main)
        painter.drawText(int(-nw / 2), 0, num_text)

        # ── "COMBO" 标签 ────────────────────────────────────────
        if combo >= 5:
            label_font = QFont()
            label_font.setFamily("Arial")
            label_font.setPixelSize(11)
            label_font.setBold(True)
            label_font.setLetterSpacing(QFont.AbsoluteSpacing, 3)
            painter.setFont(label_font)
            lfm = painter.fontMetrics()
            lw = lfm.horizontalAdvance("COMBO")
            ly = int(nh * 0.5 + 4)

            # 标签背景小条
            pad_x, pad_y = 8, 2
            brect = QRectF(-lw / 2 - pad_x, ly - lfm.ascent() - pad_y,
                           lw + pad_x * 2, lfm.height() + pad_y * 2)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(0, 0, 0, 140))
            painter.drawRoundedRect(brect, 4, 4)

            painter.setPen(QColor(255, 255, 255, 200))
            painter.drawText(int(-lw / 2), ly, "COMBO")

        painter.restore()

    def _combo_praise(self, combo: int):
        """连击结束后，若连击数够高，说一句随机夸赞。"""
        praise = random.choice(_DIALOGUES["combo_end"]).format(combo)
        self._say(praise, mood="happy", trigger_anim=False)

    # ── 鼠标点击特效生成 ───────────────────────────────────────────────
    def _spawn_click_particles(self, combo: int):
        """点击时从宠物中心爆出彩色粒子（爱心/星星/光点）。"""
        import random as _rnd

        # 颜色随连击升级：点击1次→暖色，连击→更炫彩
        warm_colors = [
            QColor("#ffe566"), QColor("#ff9f00"), QColor("#ff6b35"),
            QColor("#ff4081"), QColor("#ffd54f"), QColor("#ffab91"),
        ]
        cool_colors = [
            QColor("#40c4ff"), QColor("#69f0ae"), QColor("#e040fb"),
            QColor("#7c4dff"), QColor("#00e5ff"), QColor("#b2ff59"),
        ]
        palette = warm_colors if combo <= 2 else warm_colors + cool_colors

        # 粒子数量随连击增加
        base_count = 5 + combo * 2
        count = min(base_count, 30)

        # 粒子形状池：普通点击多为光点+少量爱心，连击加入星星
        if combo <= 1:
            shape_pool = ["circle"] * 6 + ["heart"] * 3 + ["star"] * 1
        elif combo <= 3:
            shape_pool = ["circle"] * 4 + ["heart"] * 3 + ["star"] * 3
        else:
            shape_pool = ["circle"] * 3 + ["heart"] * 3 + ["star"] * 4

        for _ in range(count):
            angle = _rnd.random() * math.pi * 2
            # 初始速度向外偏上
            speed = _rnd.uniform(40, 120 + combo * 15)
            shape = _rnd.choice(shape_pool)
            self._click_particles.append({
                "x": 0.0,
                "y": 0.0,
                "vx": math.cos(angle) * speed,
                "vy": math.sin(angle) * speed - 30 - combo * 8,  # 向上偏移
                "life": _rnd.uniform(0.5, 1.2),
                "max_life": _rnd.uniform(0.5, 1.2),
                "type": shape,
                "color": _rnd.choice(palette),
                "size": _rnd.uniform(3.0, 8.0 + combo * 1.5),
                "rotation": _rnd.random() * math.pi * 2,
                "rot_speed": _rnd.uniform(-4.0, 4.0),
            })

    def _spawn_click_ripple(self, combo: int):
        """点击时从宠物中心扩散彩色波纹。"""
        import random as _rnd
        ripple_colors = [
            QColor(255, 255, 255, 180),  # 白色（主要）
            QColor(255, 220, 100, 140),  # 金色
            QColor(255, 150, 180, 140),  # 粉色
            QColor(100, 200, 255, 140),  # 蓝色
        ]
        # 连击时多发波纹，错开时间
        ring_count = 1 + combo // 3
        for i in range(min(ring_count, 3)):
            self._click_ripples.append({
                "radius": PET_SIZE * 0.08,
                "max_radius": PET_SIZE * (0.4 + i * 0.25 + combo * 0.04),
                "life": 0.55 + i * 0.12,
                "max_life": 0.55 + i * 0.12,
                "color": _rnd.choice(ripple_colors),
                "thickness": 2.5 - i * 0.5,
            })

    def _spawn_sparks(self, count: int):
        """在宠物上方生成火花粒子（用于连击特效）。"""
        import random as _rnd
        spark_colors = [
            QColor("#ffe566"), QColor("#ff9f00"), QColor("#ff6b35"),
            QColor("#ff2d78"), QColor("#ffd54f"), QColor("#ff4081"),
            QColor("#40c4ff"), QColor("#69f0ae"),
        ]
        n = min(count, 25)  # 单次最多 25 个
        for _ in range(n):
            angle = _rnd.random() * math.pi * 2
            speed = _rnd.uniform(80, 250)
            self._sparks.append({
                "x": 0.0,
                "y": -PET_SIZE * 0.38,  # 与 combo 数字同高度
                "vx": math.cos(angle) * speed,
                "vy": math.sin(angle) * speed - 60,  # 初始向上
                "life": _rnd.uniform(0.4, 1.0),
                "color": _rnd.choice(spark_colors),
                "size": _rnd.uniform(2.5, 6.0),
            })

    # ── idle 状态：无眼底图 + 动态表情绘制 ─────────────────────────
    def _draw_idle_with_eyes(self, painter: QPainter, cx: float, cy: float, transform: dict):
        tr  = transform
        sx  = tr.get("scale_x",  1.0)
        sy  = tr.get("scale_y",  1.0)
        rot = math.degrees(tr.get("rotation", 0.0))
        oy  = tr.get("offset_y", 0.0)
        facing = tr.get("facing",  1.0)

        px   = self._idle_noeyes_px
        size = self.renderer.size if hasattr(self.renderer, 'size') else PET_SIZE

        painter.save()
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.translate(cx, cy + size * 0.5 + oy)
        painter.rotate(rot)
        painter.scale(sx * facing, sy)
        if px is not None:
            _d = px.devicePixelRatio()
            painter.drawPixmap(int(-px.width() / _d * 0.5), int(-px.height() / _d), px)

        self._draw_face(painter, sx * facing, self._face_scale)
        painter.restore()

    def _draw_eyes_overlay(self, painter: QPainter, cx: float, cy: float, transform: dict):
        """当无眼底图缺失时，在已绘制的 idle 帧上叠加动态眼睛（坐标系独立 save/restore）"""
        tr  = transform
        sx  = tr.get("scale_x",  1.0)
        sy  = tr.get("scale_y",  1.0)
        rot = math.degrees(tr.get("rotation", 0.0))
        oy  = tr.get("offset_y", 0.0)
        facing = tr.get("facing",  1.0)
        size = self.renderer.size if hasattr(self.renderer, 'size') else PET_SIZE

        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        painter.translate(cx, cy + size * 0.5 + oy)
        painter.rotate(rot)
        painter.scale(sx * facing, sy)
        self._draw_face(painter, sx * facing, self._face_scale)
        painter.restore()

    def _draw_face(self, painter: QPainter, sx: float, S: float):
        """在当前 painter 坐标系内绘制跟随眼睛和嘴巴（S = face_scale）"""
        from PyQt5.QtGui import QPainterPath, QPen
        from PyQt5.QtCore import QPointF

        # 把屏幕空间鼠标偏移映射为 [-1, +1] 范围的注视方向
        gx = max(-1.0, min(1.0, self._gaze_smooth_x / 12.0))
        gy = max(-1.0, min(1.0, self._gaze_smooth_y / 10.0))
        actual_gx = gx * (1.0 if sx >= 0 else -1.0)

        painter.setOpacity(1.0)
        painter.setPen(Qt.NoPen)

        # ── 眼睛 ────────────────────────────────────────────────────
        # 水平偏移和垂直偏移分开控制，避免向下看时眼睛贴近嘴巴
        EYE_SHIFT_X = max(2.0, 14.0 * S)   # 左右位移（保证最小位移量）
        EYE_SHIFT_Y = max(1.0,  5.0 * S)   # 上下位移（限制小，保持与嘴的距离）
        EYE_R       = max(2.0, 18.0 * S)   # 眼睛半径
        # 使用 QRectF 浮点绘制，避免 int 截断导致高 DPI 下高光错位
        eye_base  = [(-81.0 * S, -655.0 * S), (+75.0 * S, -655.0 * S)]
        for bx, by in eye_base:
            ex = bx + actual_gx * EYE_SHIFT_X
            ey = by + gy * EYE_SHIFT_Y
            painter.setBrush(QColor(10, 10, 15, 245))
            painter.drawEllipse(QRectF(ex - EYE_R, ey - EYE_R, EYE_R * 2, EYE_R * 2))
            # 高光 — 参数全部基于 EYE_R，任意 DPI 下比例恒定
            painter.setBrush(QColor(255, 255, 255, 110))
            hr = EYE_R * 0.81                                     # 高光直径
            h_cx = ex + EYE_R * 0.54 + actual_gx * EYE_R * 0.17  # 中心 x
            h_cy = ey + EYE_R * 0.13                              # 中心 y
            # 钳位：确保高光圆不超出眼球圆
            _dx, _dy = h_cx - ex, h_cy - ey
            _d = (_dx * _dx + _dy * _dy) ** 0.5
            _lim = EYE_R - hr * 0.5
            if _d > _lim > 0:
                _r = _lim / _d
                h_cx = ex + _dx * _r
                h_cy = ey + _dy * _r
            painter.drawEllipse(QRectF(h_cx - hr * 0.5, h_cy - hr * 0.5, hr, hr))

        # ── 嘴巴（1.2×） ────────────────────────────────────────────
        MOUTH_SHIFT_X = 5.0 * S
        MOUTH_SHIFT_Y = 3.5 * S
        mouth_bx, mouth_by = -3.5 * S, -612.0 * S
        mx = mouth_bx + actual_gx * MOUTH_SHIFT_X
        my = mouth_by + gy * MOUTH_SHIFT_Y
        mouth_w = 46.0 * S
        curve   = -gy * 11.52 * S
        path = QPainterPath()
        path.moveTo(QPointF(mx - mouth_w, my))
        path.quadTo(QPointF(mx, my + curve), QPointF(mx + mouth_w, my))
        pen = QPen(QColor(10, 10, 15, 220), max(1.0, 6.9 * S))
        pen.setCapStyle(Qt.RoundCap)
        painter.setPen(pen)
        painter.setBrush(Qt.NoBrush)
        painter.drawPath(path)

    # ── 鼠标事件 ─────────────────────────────────────────────────────
    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            # 吸附状态下：不立即脱离，等用户真正拖拽时才解除吸附
            if self._is_snapped:
                self._cling_press_pos = event.globalPos()
                return

            if self._is_thrown or self._is_falling:
                # 物理状态下：先记录点击，等 mouseDoubleClickEvent 窗口期
                # 用一个短 timer 区分单击 vs 双击
                self._physics_click_pos   = event.pos()
                if hasattr(self, '_physics_click_timer') and self._physics_click_timer.isActive():
                    self._physics_click_timer.stop()
                self._physics_click_timer = QTimer(self)
                self._physics_click_timer.setSingleShot(True)
                self._physics_click_timer.timeout.connect(self._on_physics_single_click)
                self._physics_click_timer.start(220)   # 220ms 内没有双击就确认为单击
                return   # 不进入拖拽流程
            _quiet = self.state.is_sleeping or getattr(self.renderer, '_frozen_stay', False)
            if _quiet:
                self._drag_from_physics = False
                self._dragging        = True
                self._drag_start_time = time.time()
                self._drag_offset     = event.globalPos() - QPoint(int(self._pet_x), int(self._pet_y))
                self._drag_history.clear()
                self.setCursor(QCursor(Qt.ClosedHandCursor))
            else:
                self._drag_from_physics = False
                self._dragging        = True
                self._drag_start_time = time.time()
                self._drag_offset     = event.globalPos() - QPoint(int(self._pet_x), int(self._pet_y))
                self._drag_history.clear()
                self.state.current_action = PetAction.DRAG
                # 立即打断随机动画，切换到 drag 动画
                self.renderer.switch_loop("drag")
                self._say(_pick("drag"), trigger_anim=False)
                self.setCursor(QCursor(Qt.ClosedHandCursor))
        elif event.button() == Qt.RightButton:
            self._trigger_right_click_effect()
            # 延迟弹菜单，让惊吓动画先播放一小段
            _pos = event.globalPos()
            QTimer.singleShot(120, lambda p=_pos: self._show_context_menu(p))

    def _on_physics_single_click(self):
        """物理弹跳中单击确认：停在当前位置"""
        self._is_thrown = self._is_falling = False
        self._throw_vx  = self._throw_vy  = 0.0
        self._target_rotation = self._current_rotation = 0.0
        self._land_squash = 0.75
        self._land_squash_timer = 0.4
        self.state.current_action = PetAction.IDLE

    def mouseMoveEvent(self, event):
        # 吸附状态下：鼠标移动超过阈值才脱离吸附并开始拖拽
        if self._cling_press_pos is not None:
            if (event.globalPos() - self._cling_press_pos).manhattanLength() > 8:
                self._cling_press_pos = None
                self._is_snapped = False
                self._snap_target_type = ""
                self._snap_target_hwnd = None
                self._dragging = True
                self._drag_start_time = time.time()
                self._drag_offset = event.globalPos() - QPoint(int(self._pet_x), int(self._pet_y))
                self._drag_history.clear()
                self.state.current_action = PetAction.DRAG
                self.renderer.switch_loop("drag")
                self._say(_pick("drag"), trigger_anim=False)
                self.setCursor(QCursor(Qt.ClosedHandCursor))
            return

        if self._dragging:
            new_pos     = event.globalPos() - self._drag_offset
            self._pet_x = float(new_pos.x())
            self._pet_y = float(new_pos.y())
            now = time.time()
            self._drag_history.append((now, self._pet_x, self._pet_y))
            while self._drag_history and now - self._drag_history[0][0] > 0.15:
                self._drag_history.pop(0)

            # 拖拽中不做磁力吸附，自由移动，松手时再检测吸附目标

    def mouseReleaseEvent(self, event):
        # 吸附状态下短按：不做任何反应，拦截状态切换
        if self._cling_press_pos is not None:
            self._cling_press_pos = None
            return

        if event.button() == Qt.LeftButton and self._dragging:
            self._dragging = False
            self.setCursor(QCursor(Qt.ArrowCursor))
            held = time.time() - self._drag_start_time
            # NOTE: 睡觉状态下拖动释放的特殊处理：
            # 短按（< 0.2s）视为点击，触发轻颤；真实拖动则静默放下，不触发抳物理
            if self.state.is_sleeping:
                self._drag_from_physics = False
                if held < 0.2:
                    self._sleep_nudge()
                return
            if getattr(self.renderer, '_frozen_stay', False):
                self._drag_from_physics = False
                return
            if held < 0.2 and not self._drag_from_physics:
                self._handle_body_click(event.pos())
                return
            self._drag_from_physics = False
            vx, vy = self._calc_throw_velocity()
            speed  = (vx**2 + vy**2)**0.5
            screen = QApplication.primaryScreen().geometry()
            # 松手后优先检测吸附目标（无论速度/高度，靠近窗口上边框就吸附）
            snap = self._snap_system.find_nearest_snap(
                self._pet_x, self._pet_y,
                int(self.winId()),
                screen,
                self._SNAP_DISTANCE,
            )
            if snap is not None:
                self._pet_x = snap.snap_x
                self._pet_y = snap.snap_y
                # NOTE: 当吸附目标窗口上边缘贴近屏幕顶部时（如最大化窗口），
                # 桌宠实际是「趴在屏幕上方」，需确保完整显示。
                if snap.snap_y < float(PET_WINDOW_MARGIN):
                    win_top = (snap.snap_y + PET_SIZE * 0.7) if snap.edge_type == "preview_top" \
                              else (snap.snap_y + PET_SIZE / 2.0)
                    if win_top < PET_SIZE * 0.4:
                        self._pet_y = float(PET_WINDOW_MARGIN)
                self._is_snapped = True
                self._snap_target_type = snap.edge_type
                self._snap_target_hwnd = snap.hwnd
                self.state.current_action = PetAction.CLING
                self._say(_pick("cling"), trigger_anim=False)
            elif speed > self._THROW_MIN:
                self._is_thrown  = True
                self._throw_vx   = vx * 0.7
                self._throw_vy   = vy * 0.7
                self.state.current_action = PetAction.FALL
                self._say(_pick("throw"), trigger_anim=False)
            else:
                ground = float(screen.height() - PET_SIZE - 40)
                if self._pet_y < ground - 10:
                    self._is_falling = True
                    self._throw_vx = self._throw_vy = 0.0
                    self.state.current_action = PetAction.FALL
                else:
                    self.state.current_action = PetAction.IDLE

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.LeftButton:
            if self._is_thrown or self._is_falling:
                # 弹跳中双击：取消单击 timer，停止 + 摸头
                if hasattr(self, '_physics_click_timer') and self._physics_click_timer.isActive():
                    self._physics_click_timer.stop()
                self._is_thrown = self._is_falling = False
                self._throw_vx  = self._throw_vy  = 0.0
                self._target_rotation = self._current_rotation = 0.0
            # NOTE: 睡觉时双击只轻颤，不触发摸头（不打断睡眠）
            if self.state.is_sleeping:
                self._sleep_nudge()
                return
            # 所有状态下双击都触发摸摸头
            self._on_pet()

    def _handle_body_click(self, local_pos: QPoint):
        rel_y = local_pos.y() - self.height() / 2
        if rel_y < -PET_SIZE * 0.25 or -PET_SIZE * 0.25 <= rel_y <= PET_SIZE * 0.25:
            self._on_pet()
        else:
            self.state.current_action = PetAction.WALK_RIGHT

    # ── 互动动作 ─────────────────────────────────────────────────────
    def _reset_interact_time(self):
        """用户与桌宠产生互动时重置空闲计时"""
        self._last_chat_time = time.time()

    def _sleep_nudge(self):
        """
        睡觉时用户点击身体的回应：短促左右轻颤。
        给一个小振幅脉冲，不设 timer，让衰减分支立即接管（约 0.3 秒消失）。
        """
        self._typing_sway_phase = 1.0
        self._typing_sway_amp   = 1.5
        self._typing_bob_phase  = 0.5
        self._typing_bob_amp    = 0.8

    # ── 滚轮 & 右键交互特效触发 ─────────────────────────────────
    def _trigger_scroll_up_effect(self):
        """上滚：累积拉伸 — 每格滚轮让宠物纵向拉长一点，连续滚动越来越长。"""
        self._scroll_target = min(1.08, self._scroll_target + 0.025)
        self._scroll_stretch_vel += 0.3
        # 粒子效果已禁用

    def _trigger_scroll_down_effect(self):
        """下滚：累积压缩 — 每格滚轮让宠物纵向压扁一点，连续滚动越来越扁。"""
        self._scroll_target = max(0.90, self._scroll_target - 0.025)
        self._scroll_stretch_vel -= 0.3
        # 粒子效果已禁用

    def _trigger_right_click_effect(self):
        """右键（全局）：轻颤惊吓 — 快速水平振荡。"""
        self._right_effect_timer = 0.30
        self._right_stretch = 0.88          # 先缩一下
        self._right_stretch_vel = 5.0       # 快速弹回并过冲到拉伸
        self._spawn_right_click_particles()

    # ── 滚轮粒子 ──────────────────────────────────────────────
    def _spawn_scroll_up_particles(self):
        """金色/白色光点从宠物底部向上飞出"""
        import random as _rnd
        up_colors = [
            QColor("#ffe566"), QColor("#ffd54f"), QColor("#ffc107"),
            QColor("#ffffff"), QColor("#fff9c4"), QColor("#ffecb3"),
        ]
        count = _rnd.randint(6, 10)
        for _ in range(count):
            angle = _rnd.uniform(-0.8, 0.8) - math.pi / 2  # 主要向上
            speed = _rnd.uniform(80, 180)
            self._scroll_particles.append({
                "x": _rnd.uniform(-30, 30),
                "y": PET_SIZE * 0.25,       # 从底部
                "vx": math.cos(angle) * speed,
                "vy": math.sin(angle) * speed,
                "life": _rnd.uniform(0.5, 0.9),
                "max_life": _rnd.uniform(0.5, 0.9),
                "color": _rnd.choice(up_colors),
                "size": _rnd.uniform(2.5, 5.5),
            })

    def _spawn_scroll_down_particles(self):
        """彩色星形/光点粒子从宠物顶部螺旋下落"""
        import random as _rnd
        down_colors = [
            QColor("#e040fb"), QColor("#7c4dff"), QColor("#40c4ff"),
            QColor("#ff4081"), QColor("#ff6e40"), QColor("#b2ff59"),
        ]
        count = _rnd.randint(8, 14)
        for _ in range(count):
            angle = _rnd.uniform(-0.6, 0.6) + math.pi / 2  # 主要向下
            speed = _rnd.uniform(60, 150)
            self._scroll_particles.append({
                "x": _rnd.uniform(-35, 35),
                "y": -PET_SIZE * 0.30,      # 从顶部
                "vx": math.cos(angle) * speed,
                "vy": math.sin(angle) * speed,
                "life": _rnd.uniform(0.4, 0.8),
                "max_life": _rnd.uniform(0.4, 0.8),
                "color": _rnd.choice(down_colors),
                "size": _rnd.uniform(2.0, 5.0),
                "rotation": _rnd.random() * math.pi * 2,
                "rot_speed": _rnd.uniform(-5.0, 5.0),
            })

    def _spawn_right_click_particles(self):
        """白色惊叹光点从宠物中心爆出"""
        import random as _rnd
        right_colors = [
            QColor(255, 255, 255, 220), QColor(255, 240, 200, 200),
            QColor(200, 220, 255, 200), QColor(255, 200, 200, 180),
        ]
        count = _rnd.randint(5, 8)
        for _ in range(count):
            angle = _rnd.random() * math.pi * 2
            speed = _rnd.uniform(50, 130)
            self._right_particles.append({
                "x": 0.0, "y": 0.0,
                "vx": math.cos(angle) * speed,
                "vy": math.sin(angle) * speed - 20,
                "life": _rnd.uniform(0.3, 0.55),
                "max_life": _rnd.uniform(0.3, 0.55),
                "color": _rnd.choice(right_colors),
                "size": _rnd.uniform(2.0, 5.0),
            })

    def _reset_walk_timer(self):
        self._auto_walk_timer  = random.uniform(20.0, 45.0)
        self._last_action_time = time.time()
        self._reset_interact_time()

    def _on_anim_done(self, action: str):
        if action == "sleep":
            self.state.is_sleeping     = True
            self.state.current_action  = PetAction.SLEEP
        elif action == "study":
            pass
        else:
            self.state.is_sleeping    = False
            if self._is_snapped:
                self.state.current_action = PetAction.CLING
            elif self._dragging:
                self.state.current_action = PetAction.DRAG
            else:
                self.state.current_action = PetAction.IDLE
            if hasattr(self.animator, 'action_timer'):
                self.animator.action_timer = 0.0
            if hasattr(self.animator, 'auto_action_timer'):
                self.animator.auto_action_timer = random.uniform(5.0, 10.0)

    def _on_feed(self):
        if self.state.is_sleeping:
            self._say("Zzz...正在睡觉呢...", mood="sleepy")
            return
        msg = self.state.feed()
        self.state.current_action = PetAction.EAT
        self.renderer.trigger_priority("eat")
        self._reset_walk_timer()
        self.game.record_action("feed")
        self._say(msg or _pick("pet"), mood=_mood_to_str(self.state.current_mood), trigger_anim=False)


    def _on_pet(self):
        if self.state.is_sleeping:
            self._say("嗯...别闹...在睡觉...", mood="sleepy")
            return
        msg = self.state.pet_touch()
        self.state.current_action = PetAction.PLAY
        self.renderer.trigger_priority("pet")
        self._reset_walk_timer()
        self.game.record_action("pet")
        self._say(msg or _pick("pet"), mood=_mood_to_str(self.state.current_mood), trigger_anim=False)


    def _on_game(self):
        if self.state.is_sleeping:
            self._say("睡着了...别吵我打球...", mood="sleepy")
            return
        self.state.current_action = PetAction.PLAY
        self.renderer.trigger_priority("play")
        self._reset_walk_timer()
        self.game.record_action("play")
        self._say(_pick("game"), mood="happy", trigger_anim=False)


    def _on_sleep(self):
        if self.state.is_sleeping:
            self._say("已经在睡觉了哦~", mood="sleepy")
            return
        msg = self.state.sleep()
        self.renderer.trigger_priority("sleep")
        self._reset_walk_timer()
        self._say(msg, mood="sleepy", trigger_anim=False)
        self.game.record_action("sleep")

        self._activity_sleeping = True

    def _on_wake(self):
        if not self.state.is_sleeping:
            self._say("还没睡觉呢~", mood="normal")
            return
        self.renderer.trigger("wake")
        msg = self.state.wake_up()
        self._reset_walk_timer()
        self._say(msg, mood="happy", trigger_anim=False)
        self._activity_sleeping = False
        self._wake_cooldown = 120.0  # 手动唤醒后 2 分钟冷却

    def _on_cat(self):
        if self.state.is_sleeping:
            self._say("Zzz...梦到小鱼干了...", mood="sleepy")
            return
        self.state.current_action = PetAction.CAT
        self.renderer.trigger_priority("cat")
        self._reset_walk_timer()
        self.game.record_action("cat")
        self.state.happiness = min(100, self.state.happiness + 8)
        self._say(_pick("cat"), mood="happy", trigger_anim=False)


    def _on_study(self):
        if self.state.is_sleeping:
            self._say("睡梦中也在学习...才怪", mood="sleepy")
            return
        self.state.current_action = PetAction.STUDY
        self.renderer.trigger_priority("study")
        self._reset_walk_timer()
        self.game.record_action("study")
        self.state.total_study_times += 1
        self.state.energy = max(0, self.state.energy - 5)
        self.state.exp += 5
        self._say(_pick("study"), mood="normal", trigger_anim=False)


    def _on_rename(self, new_name: str):
        self.state.name = new_name
        self.state.save()
        self._tray.setToolTip(f"{new_name}  右键查看菜单")
        self._say(f"以后就叫我 {new_name} 吧！", mood="happy")

    def _on_action_bubble(self, reply: str):
        """用户执行动作后，AI 的后续回复通过桌宠气泡展示"""
        self._say(reply, mood="happy")

    def _tick_dialogue(self, dt: float):
        # 拖拽 / 吸附期间暂停自动对话
        if (self._dragging or self._is_snapped
                or self._pomodoro_focusing()):
            return
        # 已删除自动说话定时器逻辑

    # ── 睡眠/唤醒（硬规则：空闲超阈值 → 睡，有动作 → 醒）────
    def _tick_sleep_wake(self, dt: float, now: float):
        """简单确定性规则，不经过 LLM。
        空闲时间统一从 ActivityObserver 读取，与休息提醒共用同一数据源。"""
        if self._pomodoro_focusing():
            return
        idle = self._activity_observer.idle_seconds

        if self._wake_cooldown > 0:
            self._wake_cooldown -= dt

        if not self.state.is_sleeping:
            # 入睡条件：空闲超过阈值 + 不在冷却中
            if idle >= self._sleep_idle_threshold and self._wake_cooldown <= 0:
                self._on_sleep()
                self._activity_sleeping = True
        else:
            # 唤醒条件：检测到新输入 + 是活动触发的睡眠
            if self._activity_sleeping and idle < 1.0:
                self._on_wake()
                self._activity_sleeping = False
                self._wake_cooldown = 30.0  # 30 秒冷却防抖动

    # ── 活动总结循环（每 ~10 活跃分钟触发一次）─────────────────
    def _tick_activity_summary(self, dt: float):
        """定期将活动缓冲总结为历史状态条目。

        LLM 可用时调用 LLM 总结；不可用时使用本地快照兜底。
        回调结果通过 _pending_summary 跨线程传递，在主线程安全处理。
        """
        # ── 处理上一轮 LLM 总结的回调结果（主线程安全）────
        if self._pending_summary is not None:
            summary, error, duration_note, snap = self._pending_summary
            self._pending_summary = None
            if summary and not error:
                self._history_store.add_entry(summary)
                self._say(f"📝 {summary}", trigger_anim=False)
            else:
                # LLM 失败或空结果 → 本地快照兜底
                if error:
                    print(f"[ERROR] 活动总结失败: {error}")
                elif not summary:
                    print("[WARN] 活动总结返回空结果")
                # 注意：describe_activity 内部已包含活跃时长，无需再拼 duration_note
                from src.activity_observer import describe_activity
                fallback = describe_activity(snap)
                if fallback:
                    self._history_store.add_entry(fallback)

        if self.state.is_sleeping or self._summary_waiting:
            return

        # 更新活跃应用（感知层）
        self._activity_observer.update()

        # 检测应用切换事件（使用原始窗口信息）
        act_snap = self._activity_observer.snapshot()
        current_app = act_snap.active_app
        if not hasattr(self, '_last_summary_app'):
            self._last_summary_app = current_app
        if current_app != self._last_summary_app:
            # 优先用原始窗口标题和进程名
            if act_snap.window_title:
                title = act_snap.window_title.strip()
                if len(title) > 40:
                    title = title[:37] + "..."
                if act_snap.process_name:
                    import os as _os
                    app_name = _os.path.splitext(act_snap.process_name)[0]
                    _FRIENDLY = {"code": "VS Code", "msedge": "Edge", "chrome": "Chrome",
                                 "firefox": "Firefox", "windowsterminal": "Terminal",
                                 "wechat": "微信", "qq": "QQ", "telegram": "Telegram",
                                 "explorer": "文件管理器", "photoshop": "Photoshop",
                                 "notion": "Notion", "obsidian": "Obsidian", "typora": "Typora",
                                 "figma": "Figma", "winword": "Word", "powershell": "PowerShell",
                                 "idea64": "IntelliJ IDEA", "pycharm64": "PyCharm"}
                    display = _FRIENDLY.get(app_name, app_name)
                    app_label = f"{display} — {title}"
                else:
                    app_label = title
            else:
                # 回退到分类标签
                import os as _os
                app_label = {"coding": "VS Code写代码", "browsing": "Chrome浏览",
                             "terminal": "终端", "chatting": "聊天软件",
                             "writing": "文档", "designing": "设计工具",
                             "gaming": "游戏", "file_mgmt": "文件管理",
                             "other": "电脑"}.get(current_app, current_app)
            self._activity_buffer.add("app", app_label)
            self._last_summary_app = current_app

        # 仅用户活跃时倒计时（idle < 60s）—— 实现真正的"活跃分钟"触发
        if act_snap.idle_seconds < 60:
            self._activity_summary_timer -= dt

        if self._activity_summary_timer <= 0:
            events_text = self._activity_buffer.flush()

            # 附加连续活跃时长
            duration_min = act_snap.active_duration_min
            duration_note = ""
            if duration_min > 5:
                mins = int(duration_min)
                hours = mins // 60
                if hours > 0:
                    duration_note = f"（已连续工作 {hours} 小时 {mins % 60} 分钟）"
                else:
                    duration_note = f"（已连续活跃 {mins} 分钟）"

            if not events_text:
                # 缓冲区为空（用户只看不操作，如看视频）→ 本地快照兜底
                # 注意：describe_activity 内部已包含活跃时长，无需再拼 duration_note
                from src.activity_observer import describe_activity
                fallback = describe_activity(act_snap)
                if fallback:
                    self._history_store.add_entry(fallback)
                    self._say(f"📝 {fallback}", trigger_anim=False)
                self._activity_summary_timer = self._activity_summary_interval
                self._activity_summary_active = 0.0
                return

            if duration_note:
                events_text += f"\n{duration_note}"

            self._activity_summary_timer = self._activity_summary_interval
            self._activity_summary_active = 0.0

            # LLM 可用时异步调用；不可用时直接本地兜底
            if self.chat_svc.enabled:
                self._summary_waiting = True
                # 闭包捕获当前快照，供回调兜底使用
                _snap = act_snap
                _dnote = duration_note

                def _cb(summary, error):
                    # 回调在后台线程 — 只存结果，不操作 UI
                    self._pending_summary = (summary, error, _dnote, _snap)
                    self._summary_waiting = False

                self.chat_svc.summarize_activity(events_text, callback=_cb)
            else:
                # 纯本地模式：直接用快照作为总结
                # 注意：describe_activity 内部已包含活跃时长，无需再拼 duration_note
                from src.activity_observer import describe_activity
                fallback = describe_activity(act_snap)
                if fallback:
                    self._history_store.add_entry(fallback)
                    self._say(f"📝 {fallback}", trigger_anim=False)

    # ── LLM 历史压缩回调（事件驱动，由 HistoryStateStore.add_entry 触发）─
    def _on_history_llm_compact(self, entries_text: str, is_old: bool, replaced: list | None):
        """HistoryStateStore 检测到需要 LLM 压缩时回调此方法。

        Args:
            entries_text: 待压缩的文本
            is_old: True 表示压缩 old summary，False 表示压缩 hourly 条目
            replaced: hourly 模式下被替换的条目列表
        """
        if self._summary_waiting or self._brain_waiting:
            return
        if not self._brain_enabled or not self.chat_svc.enabled:
            return

        def _cb(compacted, error):
            if error:
                print(f"[ERROR] 历史压缩失败: {error}")
            elif compacted:
                if is_old:
                    self._history_store.apply_old_compact(compacted)
                else:
                    self._history_store.apply_hourly_compact(compacted, replaced)
            else:
                print("[WARN] 历史压缩返回空结果")

        self.chat_svc.compact_history(entries_text, callback=_cb)

    # ── 大脑思考循环（带分层历史上下文）───────────────────────
    def _tick_brain(self, dt: float):
        """定期将感知 + 分层历史发给 LLM 大脑决策。"""
        if not self._brain_enabled:
            return
        if self.state.is_sleeping or self._brain_waiting or self._dragging:
            return
        if not self.chat_svc.enabled:
            return

        # 同步用户聊天时间
        recent = self.chat_svc._memory.get("recent", [])
        if recent:
            last_msg = recent[-1]
            msg_ts = last_msg.get("ts", 0)
            if msg_ts > self._last_chat_time:
                self._last_chat_time = msg_ts

        self._brain_timer -= dt

        # 重要事件可提前触发
        has_events = bool(self._pending_events)
        min_interval = 15.0

        if self._brain_timer <= 0 or (has_events and (time.time() - self._last_brain_tick_time) >= min_interval):
            self._brain_timer = self._brain_interval
            self._brain_waiting = True

            # 收集当前感知
            act_snap = self._activity_observer.snapshot()
            events = list(self._pending_events)
            self._pending_events.clear()

            snap = self._perception.collect(
                pet_state=self.state,
                input_state=self.input_state,
                activity_snapshot=act_snap,
                recent_events=events,
                seconds_since_last_brain_tick=time.time() - self._last_brain_tick_time,
                seconds_since_last_user_chat=time.time() - self._last_chat_time,
            )
            current_perception = self._perception.describe_for_llm(snap)
            self._last_perception_text = current_perception

            # 获取分层历史上下文
            history_context = self._history_store.build_context()

            # 拼接完整上下文
            full_context = current_perception
            if history_context:
                full_context += "\n\n【老大今日活动历史（从远到近）】\n" + history_context

            def _cb(decision, error):
                self._brain_decision.emit(decision, error or "")

            self.chat_svc.brain_tick(full_context, pet_state=self.state, callback=_cb)

    def _on_brain_decision(self, decision: dict | None, error: str):
        """处理 LLM 大脑的决策（主线程）。注意：睡眠/唤醒不再由 LLM 决策。"""
        self._brain_waiting = False
        self._last_brain_tick_time = time.time()

        if error or not decision:
            return

        thought = decision.get("thought", "")
        msg = decision.get("msg", "")
        actions_done: list[str] = []

        try:
            # 说话（talk）
            if msg:
                is_question = "？" in msg or "?" in msg
                mood = "happy" if not is_question else "normal"
                self._say(msg, mood=mood, duration=10000)
                actions_done.append(f"说话: {msg}")

            # 保存感知日志（有实质行动时）
            if actions_done or thought:
                perception_text = getattr(self, '_last_perception_text', '')
                actions_summary = "；".join(actions_done) if actions_done else "安静陪伴"
                self.chat_svc.save_brain_perception(
                    perception_text=perception_text,
                    thought=thought,
                    actions_summary=actions_summary,
                )
        except Exception as e:
            pass  # 忽略异常，避免影响用户体验


    # ── 提醒·番茄钟(P1:快捷倒计时,多条并存)──────────────────────────
    def _on_start_countdown(self, seconds: float, label: str):
        """独立窗口「开始」:新增一条倒计时(不覆盖已有;与番茄钟可并行)。
        每条带一个可点击的头顶气泡,可单独暂停/移除。"""
        cd = Countdown()
        cd.start(seconds, label)
        fl = CountdownFloat(interactive=True)
        item = {"cd": cd, "float": fl, "paused": False}
        fl.toggle_clicked.connect(lambda it=item: self._toggle_one_countdown(it))
        fl.reset_clicked.connect(lambda it=item: self._remove_one_countdown(it))
        self.countdowns.append(item)
        self._sync_timer_buttons()

    def _toggle_one_countdown(self, item: dict):
        """点气泡 ⏸/▶:暂停或继续这一条。"""
        if item not in self.countdowns:
            return
        if item["paused"]:
            item["cd"].resume(); item["paused"] = False
        else:
            item["cd"].pause();  item["paused"] = True
        item["float"].set_paused(item["paused"])
        self._sync_timer_buttons()

    def _remove_one_countdown(self, item: dict):
        """点气泡 ✕:停止并移除这一条。"""
        if item not in self.countdowns:
            return
        item["cd"].stop()
        item["float"].set_text("")
        item["float"].deleteLater()
        self.countdowns.remove(item)
        self._sync_timer_buttons()

    def _sync_timer_buttons(self):
        """同步窗口左下「暂停/重置」按钮:有任意进行中即 active,全部暂停才算已暂停。"""
        active = bool(self.countdowns)
        paused = active and all(it["paused"] for it in self.countdowns)
        self.reminder_window.set_timer_state(active, paused)

    def _on_toggle_pause(self):
        """窗口「暂停/继续」按钮:一键管全部 —— 有在跑的则全部暂停,否则全部继续。"""
        if not self.countdowns:
            return
        any_running = any(not it["paused"] for it in self.countdowns)
        for it in self.countdowns:
            if any_running:
                it["cd"].pause()
            else:
                it["cd"].resume()
            it["paused"] = any_running
            it["float"].set_paused(any_running)
        self._sync_timer_buttons()

    def _on_reset_countdown(self):
        """窗口「重置」按钮:清空全部进行中的倒计时。"""
        for it in self.countdowns:
            it["cd"].stop()
            it["float"].set_text("")
            it["float"].deleteLater()
        self.countdowns.clear()
        self.reminder_window.set_timer_state(False, False)

    def _tick_countdowns(self):
        """每帧:逐条更新气泡;暂停冻结显示;到点弹持久气泡并移除该条。"""
        for it in list(self.countdowns):
            cd, fl = it["cd"], it["float"]
            label = cd.label
            if it["paused"]:
                rem = format_remaining(cd.remaining)
                fl.set_text(f"⏸ {label} {rem}" if label else f"⏸ {rem}")
                continue
            if cd.is_done:
                cd.stop()
                text = f"{label} 时间到" if label else "时间到!"
                self.reminder_bubbles.show_bubble(text)
                fl.set_text("")
                fl.deleteLater()
                self.countdowns.remove(it)
                self._sync_timer_buttons()
                continue
            rem = format_remaining(cd.remaining)
            fl.set_text(f"⏰ {label} {rem}" if label else f"⏰ {rem}")

    def _tick_foreground(self, dt: float):
        """番茄钟与快捷倒计时各驱动一条头顶浮窗,可并行显示。"""
        if self.pomodoro.active:
            self._tick_pomodoro(dt)
        else:
            self.pomodoro_float.set_text("")
        self._tick_countdowns()

    # ── 番茄钟(P2)─────────────────────────────────────────────────────
    def _on_start_pomodoro(self, cfg: dict):
        self.pomodoro.cfg.update(cfg)
        pomodoro_store.save_pomodoro_config(self.pomodoro.cfg)
        self.pomodoro.start()
        self._setup_focus_encourage()
        self.reminder_window.set_pomodoro_state(True, False)
        self._say("开始专注!我陪你~📖", mood="happy", trigger_anim=False)
        self.renderer.trigger("study")
        self.state.current_action = PetAction.STUDY

    def _on_toggle_pomodoro_pause(self):
        if not self.pomodoro.active:
            return
        if self.pomodoro.paused:
            self.pomodoro.resume()
        else:
            self.pomodoro.pause()
            self._release_study_pose()   # 暂停即抬头,回鼠标跟随默认态
        self.reminder_window.set_pomodoro_state(True, self.pomodoro.paused)

    def _on_reset_pomodoro(self):
        self.pomodoro.reset()
        self.pomodoro_float.set_text("")
        self.reminder_window.set_pomodoro_state(False, False)
        self.reminder_window.set_pomodoro_status("未开始")
        self._release_study_pose()

    def _pomodoro_focusing(self) -> bool:
        """番茄钟正处于专注阶段(未暂停)——此时抑制自动走动/说话/睡觉,保持学习姿势。"""
        return (self.pomodoro.active and not self.pomodoro.paused
                and self.pomodoro.phase == FOCUS)

    def _release_study_pose(self):
        """番茄钟暂停/重置时:若桌宠正埋头(study 播放中或定格),立即切回 idle 鼠标跟随。
        休息阶段或本就没埋头时不动作,避免误打断其它动画。"""
        r = self.renderer
        if getattr(r, "_frozen_stay", False) or getattr(r, "_action", "") == "study":
            r.switch_loop("idle")
            self.state.current_action = PetAction.IDLE

    def _setup_focus_encourage(self):
        """每段专注随机安排 1~2 次鼓励气泡,并定下首次出现的时机。"""
        self._focus_encourage_left = random.randint(1, 2)
        focus_sec = max(30, self.pomodoro.cfg.get("focus_min", 25) * 60)
        self._focus_encourage_timer = random.uniform(focus_sec * 0.2, focus_sec * 0.5)

    def _focus_quip(self) -> str:
        """专注时的随机说话内容:多为鼓励,偶尔播报距离休息还有多久。"""
        rem = self.pomodoro.remaining
        if rem > 90 and random.random() < 0.45:
            mins = int(rem // 60) + 1
            return f"再坚持 {mins} 分钟就能休息啦,加油~⏳"
        return random.choice(_FOCUS_ENCOURAGE)

    def _tick_pomodoro(self, dt: float):
        if self.pomodoro.paused:
            self.pomodoro_float.set_text("")    # 暂停时隐藏浮窗,点「继续」后再显示
            self.reminder_window.set_pomodoro_status(f"已暂停 · {self.pomodoro.label}")
            return
        new_phase = self.pomodoro.update()
        if new_phase is not None:
            self._on_pomodoro_phase(new_phase)
        if self.pomodoro.phase == FOCUS:
            # 保持学习姿势:被打断回到 idle 时重新埋头
            if (getattr(self.renderer, "_action", "idle") == "idle"
                    and not getattr(self.renderer, "_pending", [])):
                self.renderer.trigger("study")
                self.state.current_action = PetAction.STUDY
            # 偶尔冒一句鼓励(不触发动画,埋头姿势不变)
            if self._focus_encourage_left > 0:
                self._focus_encourage_timer -= dt
                if self._focus_encourage_timer <= 0:
                    self._focus_encourage_left -= 1
                    self._say(self._focus_quip(), mood="happy", trigger_anim=False)
                    if self._focus_encourage_left > 0:
                        focus_sec = max(30, self.pomodoro.cfg.get("focus_min", 25) * 60)
                        self._focus_encourage_timer = random.uniform(focus_sec * 0.15, focus_sec * 0.35)
        rem = format_remaining(self.pomodoro.remaining)
        self.pomodoro_float.set_text(f"🍅 {self.pomodoro.label} {rem}")
        self.reminder_window.set_pomodoro_status(
            f"{self.pomodoro.label} · 已完成 {self.pomodoro.completed_focus} 轮专注")

    def _on_pomodoro_phase(self, phase: str):
        """阶段切换:自动淡出气泡播报 + 切桌宠动画(专注=study,休息=wake)。"""
        if phase == FOCUS:
            self._say("休息结束,继续加油!💪", mood="happy", trigger_anim=False)
            self.renderer.trigger("study")
            self.state.current_action = PetAction.STUDY
            self._setup_focus_encourage()
        else:
            tip = "专注结束,起来活动下~☕" if phase == SHORT_BREAK else "完成一组!好好长休一下~🌟"
            self._say(tip, mood="happy", trigger_anim=False)
            self.renderer.trigger("wake")

    def _restack_above_pet(self):
        """桌宠头顶浮动元素竖直堆叠,避免重叠。
        顺序(贴近头顶→往上):倒计时浮窗 → 番茄钟浮窗 → 聊天气泡 → 到点气泡。
        始终在头顶向上堆叠(日常同时 5 个以内足够,不回退到桌宠下方)。"""
        widgets = []
        for it in self.countdowns:
            if it["float"].isVisible():
                widgets.append(it["float"])
        if self.pomodoro_float.isVisible():
            widgets.append(self.pomodoro_float)
        if self.bubble.isVisible():
            widgets.append(self.bubble)
        if self._rest_bubble is not None and self._rest_bubble.isVisible():
            widgets.append(self._rest_bubble)
        if self._rest_overlay is not None and self._rest_overlay.isVisible():
            widgets.append(self._rest_overlay)
        widgets.extend(self.reminder_bubbles.active_bubbles())
        if not widgets:
            return
        cx = int(self._pet_x + PET_SIZE / 2)
        gap = 6
        y = int(self._pet_y) + 8                   # 最低元素底边,略压头顶;一路向上堆叠
        scr_w = QApplication.primaryScreen().geometry().width()
        margin = 12  # 距离屏幕边缘的最小像素
        for w in widgets:
            wx = int(cx - w.width() / 2)
            # 钳制水平位置，避免气泡超出屏幕边界被截断
            wx = max(margin, min(wx, scr_w - w.width() - margin))
            wy = int(y - w.height())
            if hasattr(w, 'smooth_move'):
                w.smooth_move(wx, wy)
            else:
                w.move(wx, wy)
            y = y - w.height() - gap

    # ── 休息提醒处理器 ─────────────────────────────────────────────
    def _on_rest_config_changed(self, cfg: dict):
        """设置面板保存了休息提醒配置 → 同步到核心。"""
        self.rest_reminder.cfg.update(cfg)
        if not cfg.get("enabled", True):
            self.rest_reminder.reset()
            self._cleanup_rest_bubble()
            self._cleanup_rest_overlay()
        rest_reminder_store.save_rest_reminder_config(self.rest_reminder.cfg)

    def _on_pinner_config_changed(self, cfg: dict):
        """设置面板保存了窗口置顶配置 → 同步到 WindowPinner。"""
        enabled = cfg.get("enabled", True)
        hotkey = cfg.get("hotkey_pin", "ctrl+t")
        self._pinner.enabled = enabled
        if enabled:
            self._pinner.reconfigure_hotkey(hotkey)

    def _on_brain_config_changed(self, cfg: dict):
        """设置面板保存了大脑配置 → 同步到核心。"""
        self._brain_enabled = cfg.get("enabled", True)
        self._brain_interval = cfg.get("brain_interval", 300)
        self._activity_summary_interval = cfg.get("summary_interval", 600)
        self._sleep_idle_threshold = cfg.get("sleep_idle_threshold", 300)
        self._compact_threshold = cfg.get("compact_threshold", 10)
        self._history_store.compact_threshold = self._compact_threshold
        self._brain_timer = self._brain_interval
        self._activity_summary_timer = self._activity_summary_interval
        if not self._brain_enabled:
            self._brain_waiting = False
            self._summary_waiting = False

    def _load_brain_config(self):
        """启动时加载大脑配置（自动规范化旧版本残留值）。"""
        import json
        from src.user_data import get_user_file
        VALID_BRAIN = {60, 300, 600, 1800, 3600}
        VALID_SUMMARY = {300, 600, 900, 1800, 3600}
        VALID_SLEEP = {180, 300, 600, 900}
        path = get_user_file("brain_config.json")
        try:
            if os.path.exists(path):
                with open(path, "r", encoding="utf-8") as f:
                    cfg = json.load(f)
                if isinstance(cfg, dict):
                    bi = cfg.get("brain_interval", 300)
                    si = cfg.get("summary_interval", 600)
                    st = cfg.get("sleep_idle_threshold", 300)
                    # 规范化旧版本残留值
                    if bi not in VALID_BRAIN:
                        bi = 300
                    if si not in VALID_SUMMARY:
                        si = 600
                    if st not in VALID_SLEEP:
                        st = 300
                    self._brain_enabled = cfg.get("enabled", True)
                    self._brain_interval = bi
                    self._activity_summary_interval = si
                    self._sleep_idle_threshold = st
                    ct = cfg.get("compact_threshold", 10)
                    if isinstance(ct, int) and ct >= 3:
                        self._compact_threshold = ct
        except Exception:
            pass
        self._brain_timer = self._brain_interval
        self._activity_summary_timer = self._activity_summary_interval
        # 加载持久化的历史状态
        self._load_history_state()
        self.chat_svc.history_store = self._history_store  # 加载后重新注入
        # 注入 LLM 压缩回调并跑一次 compact 做数据迁移规范化
        self._history_store.set_llm_compact_callback(self._on_history_llm_compact)
        self._history_store._compact()

    def _load_history_state(self):
        """启动时加载分层历史记忆。"""
        import json
        from src.user_data import get_user_file
        path = get_user_file("history_state.json")
        try:
            if os.path.exists(path):
                with open(path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                self._history_store = HistoryStateStore.from_dict(
                    data, compact_threshold=self._compact_threshold
                )
        except Exception:
            pass

    def _save_history_state(self):
        """持久化分层历史记忆。"""
        import json
        from src.user_data import get_user_file
        path = get_user_file("history_state.json")
        try:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(self._history_store.to_dict(), f, ensure_ascii=False, indent=2)
        except Exception:
            pass

    def _on_rest_reminder_trigger(self):
        """到时间休息 → 显示提醒气泡。"""
        self._cleanup_rest_bubble()
        self._rest_bubble = RestReminderBubble()
        self._rest_bubble.rest_accepted.connect(self._on_rest_accepted)
        self._rest_bubble.snoozed.connect(self._on_rest_snoozed)
        self._rest_bubble.dismissed.connect(self._on_rest_dismissed)
        self._rest_bubble.show()

    def _on_rest_accepted(self):
        """用户点了'开始休息' → 显示休息浮窗。"""
        self.rest_reminder.start_rest()
        self._rest_overlay = GuidedRestOverlay()
        self._rest_overlay.rest_cancelled.connect(self._on_guided_rest_cancelled)
        self._rest_overlay.show()
        self._cleanup_rest_bubble()
        self._say("好呀，起来活动一下吧~", mood="happy", trigger_anim=False)

    def _on_rest_snoozed(self):
        """用户点了'稍后再说'。"""
        self.rest_reminder.snooze()
        self._cleanup_rest_bubble()
        self._say("那再忙一会儿吧，别忘了休息哦~", mood="normal", trigger_anim=False)

    def _on_rest_dismissed(self):
        """提醒气泡自动消失或被关闭。"""
        self.rest_reminder.dismiss()
        self._cleanup_rest_bubble()

    def _on_guided_rest_cancelled(self):
        """用户点了'结束休息'。"""
        self.rest_reminder.reset()
        self._cleanup_rest_overlay()
        self._activity_observer.reset_active_time()  # 手动结束休息也清零连续工作时间

    def _on_rest_completed(self):
        """休息计时自然完成(最终 check)。"""
        self._cleanup_rest_overlay()
        self._activity_observer.reset_active_time()  # 休息完成，清零连续工作时间
        self._say("休息时间结束，感觉好多了吧~", mood="happy", trigger_anim=False)

    def _cleanup_rest_bubble(self):
        if self._rest_bubble is not None:
            try:
                self._rest_bubble.close()  # close() 内部触发 fade-out 动画,完成后自行销毁
            except Exception:
                pass
            self._rest_bubble = None

    def _cleanup_rest_overlay(self):
        if self._rest_overlay is not None:
            try:
                self._rest_overlay.close()  # close() 内部触发 fade-out 动画,完成后自行销毁
            except Exception:
                pass
            self._rest_overlay = None

    # ── 窗口置顶 ────────────────────────────────────────────────────
    def _tick_pinner(self):
        """每帧同步被钉窗口的边框位置。"""
        if self._pinner.enabled:
            self._pinner.poll_pinned_windows()

    def _on_window_pinned(self, hwnd: int):
        self._say("📌 已置顶窗口", mood="happy", trigger_anim=False, duration=2000)

    def _on_window_unpinned(self, hwnd: int):
        self._say("已取消置顶", trigger_anim=False, duration=1500)

    def _toggle_pinner_enabled(self):
        """托盘菜单入口：开关窗口置顶管理。"""
        self._pinner.toggle_enabled()
        if self._pinner.enabled:
            self._say("窗口置顶管理已开启 📌", mood="happy", trigger_anim=False, duration=2000)
        else:
            self._say("窗口置顶管理已关闭", trigger_anim=False, duration=2000)

    def _toggle_pin_foreground(self):
        """右键菜单入口：钉住/取消当前前台窗口。"""
        self._pinner.toggle_pin_for_foreground()

    def _show_reminder_window(self):
        self.reminder_window.show()
        self.reminder_window.raise_()
        self.reminder_window.activateWindow()

    def _say(self, text: str, mood: str = "normal", trigger_anim: bool = True,
             duration: int = 3200):
        # NOTE: 睡觉状态下不弹出任何文字气泡，保持安静沉浸感
        if self.state.is_sleeping:
            return
        print(f"[DEBUG] _say 显示气泡: text={text[:50]}...")
        self.bubble.show_message(text, duration=duration, mood=mood)
        # NOTE: 根据气泡文字关键词触发对应动画，增强拟人感。
        # renderer 的 ONESHOT_RETURN 动作播完后会自动回 idle，无需手动还原。
        # trigger_anim=False 时跳过：调用方已触发专属动画，避免重复/冲突。
        if trigger_anim:
            self._try_trigger_by_text(text)

    def _try_trigger_by_text(self, text: str):
        """
        识别气泡文字关键词，触发对应一次性动画。
        仅在安静 idle（鼠标跟随）状态下触发，打字动画进行中不触发。
        """
        # 睡觉/吸附/拖拽 / 番茄钟专注 时不打断
        if (self.state.is_sleeping or self._is_snapped or self._dragging
                or self._pomodoro_focusing()):
            return
        # NOTE: 打字状态中不触发关键词动画，避免与键盘互动效果冲突。
        # 关键词动画只适用于鼠标跟随的安静 idle 中。
        if self._typing_anim_timer > 0:
            return
        # 渲染器正在播一次性动作时不叠加，避免动作堆积
        renderer_busy = (
            getattr(self.renderer, "_action", "idle") in
            getattr(self.renderer, "ONESHOT_ALL", set())
        )
        if renderer_busy:
            return
        for keywords, anim in _KEYWORD_ANIM:
            if any(kw in text for kw in keywords):
                self.renderer.trigger(anim)
                # 同步 state.current_action，让 animator._NO_AUTO 保护生效
                anim_action_map = {
                    "eat":   PetAction.EAT,
                    "play":  PetAction.PLAY,
                    "pet":   PetAction.IDLE,   # pet 无独立 PetAction，用 IDLE 占位
                    "cat":   PetAction.CAT,
                    "study": PetAction.STUDY,
                }
                if anim in anim_action_map:
                    self.state.current_action = anim_action_map[anim]
                return


    # ── 托盘 & 菜单 ─────────────────────────────────────────────────
    def _make_tray_icon(self) -> QIcon:
        from PyQt5.QtGui import QPixmap
        icon = QIcon()
        base_dir = sys._MEIPASS if getattr(sys, "frozen", False) else os.path.dirname(os.path.abspath(__file__))
        # 优先使用裁剪后的紧凑托盘图标（无多余留白）
        for name in ("icon_tray.ico", "icon_tray.png", "icon.ico", "icon.png"):
            src_path = os.path.join(base_dir, "icons", name)
            if os.path.exists(src_path):
                if name.endswith(".ico"):
                    icon = QIcon(src_path)
                else:
                    base_px = QPixmap(src_path)
                    if not base_px.isNull():
                        for sz in (16, 24, 32, 48, 64):
                            icon.addPixmap(base_px.scaled(sz, sz,
                                           Qt.KeepAspectRatio,
                                           Qt.SmoothTransformation))
                if not icon.isNull():
                    break
        return icon

    # ── 共用菜单样式（DPI 缩放） ──────────────────────────────────
    def _menu_css(self):
        u = self._ui_scale
        def p(v): return max(1, round(v * u))
        def f(v): return max(7, round(v * u))
        return (
            f"QMenu {{ background:#f5f7fb; border:{max(1,round(1.5*u))}px solid #c8d4e8;"
            f"  border-radius:{p(10)}px; padding:{p(6)}px 0;"
            f"  font-family:'Microsoft YaHei'; font-size:{f(13)}px; }}"
            f"QMenu::item {{ padding:{p(6)}px {p(16)}px; color:#3a4a6a;"
            f"  border-radius:{p(6)}px; margin:{p(1)}px {p(4)}px; }}"
            f"QMenu::item:selected {{ background:#dce8fa; color:#2a5bb5; }}"
            f"QMenu::separator {{ height:1px; background:#dce4f0;"
            f"  margin:{p(4)}px {p(12)}px; }}"
            f"QSlider::groove:horizontal {{ height:{p(4)}px; background:#dce4f0;"
            f"  border-radius:{p(2)}px; }}"
            f"QSlider::handle:horizontal {{ width:{p(12)}px; height:{p(12)}px;"
            f"  margin:-{p(4)}px 0; background:#6a8fd8; border-radius:{p(6)}px; }}"
            f"QSlider::sub-page:horizontal {{ background:#6a8fd8;"
            f"  border-radius:{p(2)}px; }}"
        )

    def _mk_menu_widget(self, layout: QHBoxLayout) -> QWidget:
        """创建一个 QWidgetAction 用的容器 widget"""
        w = QWidget()
        w.setStyleSheet("background:transparent;")
        w.setLayout(layout)
        return w

    # ══════════════════════════════════════════════════════════
    #  托盘菜单
    # ══════════════════════════════════════════════════════════
    def _setup_tray(self):
        self._tray = QSystemTrayIcon(self)
        self._tray.setIcon(self._make_tray_icon())
        self._tray.setToolTip(f"{self.state.name}  右键查看菜单")
        menu = self._build_tray_menu()
        self._tray.setContextMenu(menu)
        self._tray.activated.connect(self._on_tray_activated)
        self._tray.show()

    def _build_tray_menu(self) -> QMenu:
        u = self._ui_scale
        p = lambda v: max(1, round(v * u))
        f = lambda v: max(7, round(v * u))
        m = QMenu()
        m.setWindowFlags(m.windowFlags() | Qt.FramelessWindowHint | Qt.NoDropShadowWindowHint)
        m.setAttribute(Qt.WA_TranslucentBackground)
        m.setStyleSheet(self._menu_css())

        # ── 状态头部 ──
        st = self.state; qs = self.input_state
        hdr = QHBoxLayout(); hdr.setContentsMargins(p(12), p(4), p(12), p(4))
        name_lbl = QLabel(f"🐱 {st.name}")
        name_lbl.setFont(QFont("Microsoft YaHei", f(12), QFont.Bold))
        name_lbl.setStyleSheet(f"color:#3a4a6a;background:transparent;")
        hdr.addWidget(name_lbl)
        lvl_lbl = QLabel(f"Lv.{st.level}")
        lvl_lbl.setFont(QFont("Microsoft YaHei", f(10)))
        lvl_lbl.setStyleSheet(f"color:#8a6a50;background:transparent;font-weight:bold;")
        hdr.addWidget(lvl_lbl)
        hdr.addStretch()
        keys_lbl = QLabel(f"⌨{qs.today_keystrokes}")
        keys_lbl.setFont(QFont("Microsoft YaHei", f(9)))
        keys_lbl.setStyleSheet(f"color:#8a90a0;background:transparent;")
        hdr.addWidget(keys_lbl)
        hdr.addSpacing(p(6))
        clk_lbl = QLabel(f"🖱{qs.today_mouse_clicks}")
        clk_lbl.setFont(QFont("Microsoft YaHei", f(9)))
        clk_lbl.setStyleSheet(f"color:#8a90a0;background:transparent;")
        hdr.addWidget(clk_lbl)
        wa_hdr = QWidgetAction(m); wa_hdr.setDefaultWidget(self._mk_menu_widget(hdr))
        m.addAction(wa_hdr)
        m.addSeparator()

        # ── 工具入口 ──
        a_chat = QAction("💬 聊天", m)
        a_chat.triggered.connect(self._open_chat_dialog)
        m.addAction(a_chat)
        a_mem = QAction("📝 记忆管理", m)
        a_mem.triggered.connect(self._open_memory_from_tray)
        m.addAction(a_mem)
        a_cb = QAction("📋 剪贴板", m)
        a_cb.triggered.connect(self._show_clipboard_window)
        m.addAction(a_cb)
        m.addSeparator()

        # ── 各项设置 → 独立小窗口 ──
        a_pin = QAction("📌 窗口置顶", m)
        a_pin.triggered.connect(self._show_pinner_dialog)
        m.addAction(a_pin)
        a_rest = QAction("🛌 休息提醒", m)
        a_rest.triggered.connect(self._show_rest_dialog)
        m.addAction(a_rest)
        a_brain = QAction("🧠 自主思考", m)
        a_brain.triggered.connect(self._show_brain_dialog)
        m.addAction(a_brain)
        a_api = QAction("🤖 API 配置", m)
        a_api.triggered.connect(self._show_api_dialog)
        m.addAction(a_api)

        m.addSeparator()
        a_quit = QAction("❌ 退出", m); a_quit.triggered.connect(self._quit)
        m.addAction(a_quit)
        return m

    # ══════════════════════════════════════════════════════════
    #  各设置项的独立小窗口
    # ══════════════════════════════════════════════════════════
    def _make_dialog(self, title: str) -> QWidget:
        u = self._ui_scale; p = lambda v: max(1, round(v * u)); f = lambda v: max(7, round(v * u))
        win = QWidget(None)
        win.setWindowTitle(title)
        win.setWindowFlags(Qt.Window | Qt.WindowCloseButtonHint | Qt.WindowStaysOnTopHint)
        # 统一现代暖色主题 stylesheet（级联到所有子控件）
        win.setStyleSheet(f"""
            QWidget{{
                background:{'#fdf6f0'};
                font-family:"Microsoft YaHei";
                color:{'#5a4035'};
            }}
            QLabel{{
                background:transparent;
                border:none;
                color:{'#5a4035'};
                font-size:{f(11)}px;
            }}
            QCheckBox{{
                background:transparent;
                color:{'#5a4035'};
                font-size:{f(11)}px;
                spacing:{p(8)}px;
            }}
            QCheckBox::indicator{{
                width:{p(18)}px;
                height:{p(18)}px;
                border-radius:{p(4)}px;
                border:1.5px solid {'#d4c4b8'};
                background:white;
            }}
            QCheckBox::indicator:checked{{
                background:{'#c4784a'};
                border:1.5px solid {'#c4784a'};
            }}
            QLineEdit{{
                background:white;
                color:{'#5a4035'};
                border:1.5px solid {'#e8d8cc'};
                border-radius:{p(6)}px;
                padding:{p(5)}px {p(9)}px;
                font-size:{f(11)}px;
                selection-background-color:{'#c4784a'};
            }}
            QLineEdit:focus{{
                border:1.5px solid {'#c4784a'};
            }}
            QComboBox{{
                background:white;
                color:{'#5a4035'};
                border:1.5px solid {'#e8d8cc'};
                border-radius:{p(6)}px;
                padding:{p(5)}px {p(9)}px;
                font-size:{f(11)}px;
                min-width:{p(80)}px;
            }}
            QComboBox:hover{{
                border:1.5px solid {'#c4784a'};
            }}
            QComboBox::drop-down{{
                border:none;
                width:{p(22)}px;
            }}
            QComboBox QAbstractItemView{{
                background:white;
                border:1px solid {'#e8d8cc'};
                selection-background-color:{'#f5ede4'};
                selection-color:{'#5a4035'};
                border-radius:{p(4)}px;
            }}
        """)
        root = QVBoxLayout(win)
        root.setContentsMargins(p(18), p(16), p(18), p(16))
        root.setSpacing(p(10))
        return win, root

    def _dialog_close_btn(self, win, root):
        u = self._ui_scale; p = lambda v: max(1, round(v * u)); f = lambda v: max(7, round(v * u))
        btn = QPushButton("关闭"); btn.setFixedHeight(p(34))
        btn.setCursor(Qt.PointingHandCursor)
        btn.setFont(QFont("Microsoft YaHei", f(11), QFont.Bold))
        btn.setStyleSheet(
            f"QPushButton{{background:{'#c4784a'};color:white;border:none;"
            f"border-radius:{p(8)}px;padding:{p(7)}px {p(28)}px;"
            f"font-size:{f(11)}px;font-weight:bold;}}"
            f"QPushButton:hover{{background:{'#b06838'};}}")
        btn.clicked.connect(win.close); root.addWidget(btn)

    def _show_pinner_dialog(self):
        from src.window_pinner import WindowPinner
        win, root = self._make_dialog("📌 窗口置顶")
        cfg = WindowPinner._load_config()
        u = self._ui_scale; p = lambda v: max(1, round(v * u))

        cb = QCheckBox("开启窗口置顶管理"); cb.setChecked(cfg.get("enabled", True))
        root.addWidget(cb)

        hr = QHBoxLayout(); root.addLayout(hr)
        hr.addWidget(QLabel("热键:"))
        inp = QLineEdit(cfg.get("hotkey_pin", "ctrl+t")); inp.setFixedWidth(p(100)); hr.addWidget(inp)
        hr.addStretch()

        hr2 = QHBoxLayout(); root.addLayout(hr2)
        hr2.addWidget(QLabel("边框色:"))
        clr = QLineEdit(cfg.get("frame_color", "#0080ff")); clr.setFixedWidth(p(80)); hr2.addWidget(clr)
        hr2.addStretch()
        root.addWidget(QLabel("按 Ctrl+T 钉住前台窗口，再按取消。"))
        root.addStretch()

        def _save():
            nonlocal cfg
            enabled = cb.isChecked(); hotkey = inp.text().strip(); color = clr.text().strip()
            cfg = {"enabled": enabled, "hotkey_pin": cfg["hotkey_pin"], "frame_color": cfg["frame_color"]}
            pinner = WindowPinner.__new__(WindowPinner)
            mods, vk = pinner._parse_hotkey(hotkey)
            if mods and vk: cfg["hotkey_pin"] = hotkey
            if color and len(color) == 7 and color.startswith("#"): cfg["frame_color"] = color
            import json; from src.user_data import get_user_file
            with open(get_user_file("pinner_config.json"), "w", encoding="utf-8") as f:
                json.dump(cfg, f, ensure_ascii=False, indent=2)
            self._pinner.enabled = enabled
            self._pinner.reconfigure_hotkey(cfg["hotkey_pin"]); win.close()
        save_btn = QPushButton("保存"); save_btn.clicked.connect(_save)
        self._dialog_save_btn(win, root, save_btn)
        self._pinner_dialog = win
        win.show()

    def _show_rest_dialog(self):
        from src import rest_reminder_store
        from src.rest_reminder import DEFAULT_CONFIG as REST_DEFAULT
        win, root = self._make_dialog("🛌 休息提醒")
        cfg = rest_reminder_store.load_rest_reminder_config()
        if cfg is None: cfg = dict(REST_DEFAULT)
        u = self._ui_scale; p = lambda v: max(1, round(v * u))

        cb = QCheckBox("开启久坐提醒"); cb.setChecked(cfg.get("enabled", True))
        root.addWidget(cb)

        hr1 = QHBoxLayout(); root.addLayout(hr1)
        hr1.addWidget(QLabel("提醒间隔:"))
        wd_cb = QComboBox(); wd_cb.addItems(["1 分钟","10 分钟","20 分钟","30 分钟","45 分钟","60 分钟"])
        wd_map = {1:0,10:1,20:2,30:3,45:4,60:5}
        wd_cb.setCurrentIndex(wd_map.get(cfg.get("work_duration",45),4))
        hr1.addWidget(wd_cb); hr1.addStretch()

        hr2 = QHBoxLayout(); root.addLayout(hr2)
        hr2.addWidget(QLabel("休息时长:"))
        rd_cb = QComboBox(); rd_cb.addItems(["1 分钟","3 分钟","5 分钟","10 分钟","15 分钟"])
        rd_map = {1:0,3:1,5:2,10:3,15:4}
        rd_cb.setCurrentIndex(rd_map.get(cfg.get("rest_duration",5),2))
        hr2.addWidget(rd_cb); hr2.addStretch()
        root.addStretch()

        def _save():
            try:
                wd = int(wd_cb.currentText().replace(" 分钟",""))
                rd = int(rd_cb.currentText().replace(" 分钟",""))
                new_cfg = {"enabled":cb.isChecked(),"work_duration":wd,"rest_duration":rd,
                           "idle_reset_threshold":60,"snooze_duration":5}
                rest_reminder_store.save_rest_reminder_config(new_cfg)
                if hasattr(self,'rest_reminder'):
                    self.rest_reminder.cfg.update(new_cfg)
                    if not new_cfg.get("enabled",True): self.rest_reminder.reset()
                win.close()
            except Exception: pass
        save_btn = QPushButton("保存"); save_btn.clicked.connect(_save)
        self._dialog_save_btn(win, root, save_btn)
        self._rest_dialog = win
        win.show()

    def _show_brain_dialog(self):
        win, root = self._make_dialog("🧠 自主思考")
        cfg = self._load_brain_config_raw()
        u = self._ui_scale; p = lambda v: max(1, round(v * u))

        cb = QCheckBox("开启自主思考"); cb.setChecked(cfg.get("enabled",True))
        root.addWidget(cb)
        root.addWidget(QLabel("宠物通过键盘鼠标感知你的活动。"))

        combos = {}
        for label, options, idx_map, cur_val in [
            ("思考频率:",["每 1 分钟","每 5 分钟","每 10 分钟","每 半小时","每 1 小时"],
             {60:0,300:1,600:2,1800:3,3600:4}, cfg.get("brain_interval",300)),
            ("总结间隔:",["每 5 分钟","每 10 分钟","每 15 分钟","每 30 分钟","每 1 小时"],
             {300:0,600:1,900:2,1800:3,3600:4}, cfg.get("summary_interval",600)),
            ("闲置睡眠:",["3 分钟","5 分钟","10 分钟","15 分钟"],
             {180:0,300:1,600:2,900:3}, cfg.get("sleep_idle_threshold",300)),
            ("压缩阈值:",["5 条","10 条","15 条","20 条","30 条","50 条"],
             {5:0,10:1,15:2,20:3,30:4,50:5}, cfg.get("compact_threshold",10)),
        ]:
            hr = QHBoxLayout(); root.addLayout(hr)
            hr.addWidget(QLabel(label))
            c = QComboBox(); c.addItems(options); c.setCurrentIndex(idx_map.get(cur_val,1))
            hr.addWidget(c); hr.addStretch()
            combos[label] = c
        root.addStretch()

        def _save():
            try:
                def _parse(cb_text):
                    import re; nums = re.findall(r'\d+', cb_text); n = int(nums[0]) if nums else 300
                    if "半小时" in cb_text: n=1800
                    elif "小时" in cb_text: n*=3600
                    elif "分钟" in cb_text or "分" in cb_text: n*=60 if n<60 else 1
                    return n
                new_cfg = {"enabled":cb.isChecked(),
                    "brain_interval":_parse(combos["思考频率:"].currentText()),
                    "summary_interval":_parse(combos["总结间隔:"].currentText()),
                    "sleep_idle_threshold":_parse(combos["闲置睡眠:"].currentText())//60,
                    "compact_threshold":int(re.findall(r'\d+',combos["压缩阈值:"].currentText())[0])}
                import json; from src.user_data import get_user_file
                with open(get_user_file("brain_config.json"),"w",encoding="utf-8") as f:
                    json.dump(new_cfg,f,ensure_ascii=False,indent=2)
                self._apply_brain_config(new_cfg); win.close()
            except Exception: pass
        save_btn = QPushButton("保存"); save_btn.clicked.connect(_save)
        self._dialog_save_btn(win, root, save_btn)
        self._brain_dialog = win
        win.show()

    def _show_api_dialog(self):
        win, root = self._make_dialog("🤖 API 配置")
        config = self.chat_svc.config if self.chat_svc else {"api_url":"","api_key":"","model":"","no_think":True}
        u = self._ui_scale; p = lambda v: max(1, round(v * u)); f = lambda v: max(7, round(v * u))

        inps = {}
        for label, key, ph, is_pw in [
            ("URL:","api_url","https://api.openai.com/v1",False),
            ("Key:","api_key","sk-...",True),
            ("模型:","model","gpt-3.5-turbo / deepseek-chat",False),
        ]:
            hr = QHBoxLayout(); root.addLayout(hr)
            hr.addWidget(QLabel(label))
            inp = QLineEdit(config.get(key,"")); inp.setPlaceholderText(ph)
            if is_pw: inp.setEchoMode(QLineEdit.Password)
            hr.addWidget(inp); inps[key] = inp

        nt_cb = QCheckBox("禁用深度思考 (no_think)"); nt_cb.setChecked(config.get("no_think",True))
        root.addWidget(nt_cb)

        status_lbl = QLabel("已配置" if self.chat_svc.enabled else "未配置")
        status_lbl.setStyleSheet(
            f"QLabel{{color:{'#8a7060'};font-size:{f(10)}px;"
            f"background:transparent;border:none;font-style:italic;}}")
        root.addWidget(status_lbl)
        root.addStretch()

        # 按钮行：保存 | 测试 |   | 关闭
        br = QHBoxLayout(); root.addLayout(br)
        def _save():
            url = inps["api_url"].text().strip(); key = inps["api_key"].text().strip()
            model = inps["model"].text().strip()
            self.chat_svc.update_config(url, key, model, no_think=nt_cb.isChecked())
            status_lbl.setText("已配置" if self.chat_svc.enabled else "未配置")
        def _test():
            from src.chat_service import test_connection
            ok, msg = test_connection(inps["api_url"].text().strip(),
                                       inps["api_key"].text().strip(),
                                       inps["model"].text().strip())
            status_lbl.setText(f"✓ {msg}" if ok else f"✗ {msg}")

        for text, slot, is_primary in [("保存", _save, True), ("测试", _test, False)]:
            btn = QPushButton(text); btn.setFixedHeight(p(34))
            btn.setCursor(Qt.PointingHandCursor)
            btn.setFont(QFont("Microsoft YaHei", f(11), QFont.Bold if is_primary else QFont.Normal))
            if is_primary:
                btn.setStyleSheet(
                    f"QPushButton{{background:{'#c4784a'};color:white;border:none;"
                    f"border-radius:{p(8)}px;padding:{p(7)}px {p(24)}px;"
                    f"font-size:{f(11)}px;font-weight:bold;}}"
                    f"QPushButton:hover{{background:{'#b06838'};}}")
            else:
                btn.setStyleSheet(
                    f"QPushButton{{background:transparent;color:{'#8a7060'};"
                    f"border:1.5px solid {'#d4c4b8'};border-radius:{p(8)}px;"
                    f"padding:{p(7)}px {p(24)}px;font-size:{f(11)}px;}}"
                    f"QPushButton:hover{{background:{'#f5ede4'};border:1.5px solid {'#c4784a'};}}")
            btn.clicked.connect(slot); br.addWidget(btn)
        br.addStretch()
        self._dialog_close_btn(win, root)
        self._api_dialog = win
        win.show()

    def _dialog_save_btn(self, win, root, save_btn):
        u = self._ui_scale; p = lambda v: max(1, round(v * u)); f = lambda v: max(7, round(v * u))
        h = QHBoxLayout()
        save_btn.setFixedHeight(p(34))
        save_btn.setCursor(Qt.PointingHandCursor)
        save_btn.setFont(QFont("Microsoft YaHei", f(11), QFont.Bold))
        save_btn.setStyleSheet(
            f"QPushButton{{background:{'#c4784a'};color:white;border:none;"
            f"border-radius:{p(8)}px;padding:{p(7)}px {p(24)}px;"
            f"font-size:{f(11)}px;font-weight:bold;}}"
            f"QPushButton:hover{{background:{'#b06838'};}}")
        h.addWidget(save_btn)
        close_btn = QPushButton("取消"); close_btn.setFixedHeight(p(34))
        close_btn.setCursor(Qt.PointingHandCursor)
        close_btn.setFont(QFont("Microsoft YaHei", f(11)))
        close_btn.setStyleSheet(
            f"QPushButton{{background:transparent;color:{'#8a7060'};"
            f"border:1.5px solid {'#d4c4b8'};border-radius:{p(8)}px;"
            f"padding:{p(7)}px {p(24)}px;font-size:{f(11)}px;}}"
            f"QPushButton:hover{{background:{'#f5ede4'};border:1.5px solid {'#c4784a'};}}")
        close_btn.clicked.connect(win.close)
        h.addWidget(close_btn); h.addStretch()
        root.addLayout(h)

    # ══════════════════════════════════════════════════════════
    #  配置加载 / 应用（运行时使用）
    # ══════════════════════════════════════════════════════════

    def _load_brain_config_raw(self) -> dict:
        import json
        from src.user_data import get_user_file
        path = get_user_file("brain_config.json")
        defaults = {"enabled": True, "brain_interval": 300, "summary_interval": 600,
                    "sleep_idle_threshold": 300, "compact_threshold": 10}
        try:
            if os.path.exists(path):
                with open(path, "r", encoding="utf-8") as f:
                    saved = json.load(f)
                if isinstance(saved, dict):
                    defaults.update({k: v for k, v in saved.items() if k in defaults})
        except Exception:
            pass
        return defaults

    def _apply_brain_config(self, cfg: dict):
        self._brain_enabled = cfg.get("enabled", True)
        self._brain_interval = cfg.get("brain_interval", 300)
        self._activity_summary_interval = cfg.get("summary_interval", 600)
        self._sleep_idle_threshold = cfg.get("sleep_idle_threshold", 300)
        self._compact_threshold = cfg.get("compact_threshold", 10)
        self._history_store.compact_threshold = self._compact_threshold
        self._brain_timer = self._brain_interval
        self._activity_summary_timer = self._activity_summary_interval
        if not self._brain_enabled:
            self._brain_waiting = False
            self._summary_waiting = False

    def _open_chat_dialog(self):
        from src.knowledge_hub import KnowledgeHub
        self._chat_win = KnowledgeHub(self.chat_svc, parent_panel=None, parent=None)
        self._chat_win.setWindowTitle(f"💬 和 {self.state.name} 聊天")
        self._chat_win.show()

    def _open_memory_from_tray(self):
        from src.knowledge_hub import KnowledgeHub
        self._mem_win_tray = KnowledgeHub(self.chat_svc, parent_panel=None, parent=None)
        self._mem_win_tray.show()

    def _on_tray_activated(self, reason):
        if reason == QSystemTrayIcon.DoubleClick:
            self.showNormal(); self.raise_(); self.activateWindow()

    def _set_opacity(self, val: int):
        self._opacity_pct = val; self.update()

    # ── 剪贴板 ─────────────────────────────────────────────────
    def _on_clipboard_changed(self):
        """系统剪贴板内容变化时触发。"""
        if self._clipboard_ignore_next:
            self._clipboard_ignore_next = False
            return
        mime = QApplication.clipboard().mimeData()
        if not mime.hasText():
            return
        text = mime.text().strip()
        if not text:
            return
        self._add_clipboard_item(text)

    def _add_clipboard_item(self, text: str):
        """将文本加入剪贴板历史（去重 + 上限管理）。"""
        import hashlib
        from src.clipboard_store import save_clipboard_history, MAX_ITEMS, MAX_TEXT_LEN
        text = text[:MAX_TEXT_LEN]

        # 去重：相同文本移到顶部
        for item in self._clipboard_items:
            if item["text"] == text:
                self._clipboard_items.remove(item)
                item["ts"] = time.time()
                insert_at = sum(1 for i in self._clipboard_items if i.get("pinned"))
                self._clipboard_items.insert(insert_at, item)
                save_clipboard_history(self._clipboard_items)
                if self._clipboard_win and self._clipboard_win.isVisible():
                    self._clipboard_win._render_items()
                return

        # 新条目
        uid = f"cb_{int(time.time()*1000)}_{hashlib.md5(text.encode()).hexdigest()[:6]}"
        item = {"id": uid, "text": text, "ts": time.time(), "pinned": False}
        insert_at = sum(1 for i in self._clipboard_items if i.get("pinned"))
        self._clipboard_items.insert(insert_at, item)

        # 超过上限则删除最旧的非置顶条目
        if len(self._clipboard_items) > MAX_ITEMS:
            unpinned = [(idx, it) for idx, it in enumerate(self._clipboard_items) if not it.get("pinned")]
            if unpinned:
                oldest_idx = max(idx for idx, _ in unpinned)
                self._clipboard_items.pop(oldest_idx)
            else:
                self._clipboard_items.pop()

        save_clipboard_history(self._clipboard_items)
        if self._clipboard_win and self._clipboard_win.isVisible():
            self._clipboard_win._render_items()

    def _show_clipboard_window(self):
        """打开剪贴板窗口。"""
        from src.clipboard_window import ClipboardWindow
        if self._clipboard_win is None:
            self._clipboard_win = ClipboardWindow(self._clipboard_items, parent=None)
        else:
            self._clipboard_win._render_items()
        self._clipboard_win.show()
        self._clipboard_win.raise_()
        self._clipboard_win.activateWindow()

    def _show_context_menu(self, global_pos: QPoint):
        menu = QMenu(self)
        menu.setWindowFlags(Qt.Popup | Qt.FramelessWindowHint | Qt.NoDropShadowWindowHint)
        menu.setAttribute(Qt.WA_TranslucentBackground)
        menu.setStyleSheet(self._menu_css())
        u = self._ui_scale
        _p = lambda v: max(1, round(v * u))
        _f = lambda v: max(7, round(v * u))

        # ── 状态头部 ──
        st = self.state; qs = self.input_state
        hdr = QWidget(); hdr.setAttribute(Qt.WA_TranslucentBackground)
        hl = QHBoxLayout(hdr); hl.setContentsMargins(_p(12), _p(4), _p(12), _p(4))
        name_lbl = QLabel(f"🐱 {st.name}"); name_lbl.setStyleSheet(f"color:#3a4a6a; font-size:{_f(12)}px; background:transparent; font-weight:bold;")
        hl.addWidget(name_lbl)
        lvl_lbl = QLabel(f"Lv.{st.level}"); lvl_lbl.setStyleSheet(f"color:#8a6a50; font-size:{_f(10)}px; background:transparent; font-weight:bold;")
        hl.addWidget(lvl_lbl)
        hl.addStretch()
        mood_emoji = {"happy":"😊","normal":"😐","sad":"😢","hungry":"😋","sleepy":"😴","sleeping":"💤"}.get(st.current_mood, "😊")
        mood_lbl = QLabel(mood_emoji); mood_lbl.setStyleSheet(f"font-size:{_f(13)}px; background:transparent;")
        hl.addWidget(mood_lbl)
        hwa = QWidgetAction(self); hwa.setDefaultWidget(hdr); menu.addAction(hwa)
        menu.addSeparator()
        # ── 日常 ──
        for label, slot in [("🍔 喂食", self._on_feed),
                             ("📖 学习", self._on_study),
                             ("💤 睡觉", self._on_sleep),
                             ("🌅 唤醒", self._on_wake)]:
            a = QAction(label, self); a.triggered.connect(slot); menu.addAction(a)
        menu.addSeparator()
        # ── 不透明度 ──
        ow = QWidget(); ow.setAttribute(Qt.WA_TranslucentBackground)
        ol = QHBoxLayout(ow); ol.setContentsMargins(_p(16), _p(4), _p(16), _p(4))
        lbl = QLabel("不透明度"); lbl.setStyleSheet(f"color:#8a96b0; font-size:{_f(12)}px; background:transparent;")
        sld = QSlider(Qt.Horizontal); sld.setRange(20, 100); sld.setValue(self._opacity_pct)
        sld.setFixedWidth(_p(90)); sld.valueChanged.connect(self._set_opacity)
        ol.addWidget(lbl); ol.addWidget(sld)
        wa = QWidgetAction(self); wa.setDefaultWidget(ow); menu.addAction(wa)
        # ── 提醒·番茄钟(与不透明度同款行:灰字 + 同左边距 + 右侧"打开"按钮平衡滑块)──
        rw = QWidget(); rw.setAttribute(Qt.WA_TranslucentBackground)
        rl = QHBoxLayout(rw); rl.setContentsMargins(_p(16), _p(4), _p(16), _p(4)); rl.setSpacing(_p(8))
        rlbl = QLabel("提醒·番茄钟")
        rlbl.setStyleSheet(f"color:#8a96b0; font-size:{_f(12)}px; background:transparent;")
        ropen = QPushButton("打开"); ropen.setCursor(Qt.PointingHandCursor); ropen.setFixedSize(_p(58), _p(24))
        ropen.setStyleSheet(
            f"QPushButton{{background:#dce8fa; color:#2a5bb5; border:none;"
            f"border-radius:{_p(6)}px; font-size:{_f(11)}px;}}"
            f"QPushButton:hover{{background:#c9ddf6;}}")
        ropen.clicked.connect(lambda *_: (menu.close(), QTimer.singleShot(0, self._show_reminder_window)))
        rl.addWidget(rlbl); rl.addStretch(); rl.addWidget(ropen)
        rwa = QWidgetAction(self); rwa.setDefaultWidget(rw); menu.addAction(rwa)
        menu.addSeparator()
        # ── 互动 ──
        for label, slot in [("✋ 摸摸头", self._on_pet),
                             ("🏸 羽毛球", self._on_game),
                             ("🐱 变猫猫", self._on_cat)]:
            a = QAction(label, self); a.triggered.connect(slot); menu.addAction(a)
        menu.addSeparator()
        # ── 窗口置顶 ──
        a_pin = QAction("📌 窗口置顶", self)
        a_pin.triggered.connect(self._toggle_pin_foreground)
        menu.addAction(a_pin)
        menu.addSeparator()
        # ── 底部 ──
        a_cb = QAction("📋 剪贴板", self)
        a_cb.triggered.connect(self._show_clipboard_window)
        menu.addAction(a_cb)
        # ── 弹出位置：避让桌宠，优先出现在宠物右侧 ──
        msz = menu.sizeHint()
        scr = QApplication.primaryScreen().availableGeometry()
        gap = round(-10 * u)
        pet_r = int(self._pet_x) + PET_SIZE
        pet_l = int(self._pet_x)
        mx = pet_r + gap
        if mx + msz.width() > scr.right():
            mx = pet_l - gap - msz.width()
        mx = max(scr.left(), min(mx, scr.right() - msz.width()))
        my = int(self._pet_y) + PET_SIZE * 2 // 3
        my = max(scr.top(), min(my, scr.bottom() - msz.height()))
        menu.exec_(QPoint(mx, my))

    def _quit(self):
        self._pinner.cleanup()
        self.monitor.stop()
        self.state.save()
        self.game.save()
        self.chat_svc.save_config()
        rest_reminder_store.save_rest_reminder_config(self.rest_reminder.cfg)
        # 保存剪贴板历史
        from src.clipboard_store import save_clipboard_history
        save_clipboard_history(self._clipboard_items)
        # 保存大脑配置
        try:
            import json
            from src.user_data import get_user_file
            with open(get_user_file("brain_config.json"), "w", encoding="utf-8") as f:
                json.dump({"enabled": self._brain_enabled, "brain_interval": self._brain_interval, "summary_interval": self._activity_summary_interval, "sleep_idle_threshold": self._sleep_idle_threshold, "compact_threshold": self._compact_threshold}, f, ensure_ascii=False, indent=2)
        except Exception:
            pass
        self._save_history_state()
        QApplication.quit()

    def closeEvent(self, event):
        event.ignore(); self.hide()


def main():
    global PET_SIZE
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    # ── 根据屏幕逻辑高度动态调整桌宠尺寸 ──
    # AA_EnableHighDpiScaling 已按 DPR 缩放逻辑坐标，
    # 此处只需用逻辑高度适配不同物理屏幕，Qt 自动处理 DPR 放大
    _scr = QApplication.primaryScreen()
    if _scr:
        _scale = min(1.0, _scr.geometry().height() / _DESIGN_H)
        PET_SIZE = max(120, int(210 * _scale))
    window = PetWindow()
    sys.exit(app.exec_())

if __name__ == "__main__":
    main()
