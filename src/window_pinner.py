"""
窗口置顶管理器 — PowerToys Always On Top 功能移植。

通过快捷键（默认 Ctrl+T）将当前前台窗口钉住在最前，
并绘制彩色圆角边框标识。支持窗口跟踪、排除列表。

架构：
  WindowPinner(QObject) ← 在 main.py PetWindow 中初始化
    ├─ PinBorder(QWidget)      帧边框覆盖窗口（位于目标窗口后方）
    ├─ RegisterHotKey / Qt nativeEvent  全局热键（主）
    ├─ pynput GlobalHotKeys             全局热键（备）
    ├─ Win32 SetWindowPos       窗口 z-order 操作
    └─ Win32 SetLayeredWindowAttributes  透明度控制

关键设计（参考 PowerToys）：
  - 边框窗口位于被钉窗口**后方**（z-order），不遮挡交互
  - 双热键注册：RegisterHotKey（Qt nativeEvent）+ pynput 兜底
  - 逐帧轮询边框位置（简化，避免跨线程 WinEvent 钩子复杂性）
"""

from __future__ import annotations

import ctypes
import json
import os
import time
from ctypes import wintypes

from PyQt5.QtCore import (
    Qt, QObject, QTimer, QRectF, pyqtSignal,
)
from PyQt5.QtGui import (
    QPainter, QPen, QColor, QBrush, QPainterPath,
)
from PyQt5.QtWidgets import QWidget, QApplication

# ═══════════════════════════════════════════════════════════════
# Win32 API 声明
# ═══════════════════════════════════════════════════════════════

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32

# ── HWND 特殊值 ──
HWND_TOPMOST = wintypes.HWND(-1)
HWND_NOTOPMOST = wintypes.HWND(-2)

# ── SetWindowPos 常量 ──
SWP_NOMOVE = 0x0002
SWP_NOSIZE = 0x0001
SWP_NOACTIVATE = 0x0010
SWP_SHOWWINDOW = 0x0040
SWP_NOZORDER = 0x0004

# ── GetWindowLong 常量 ──
GWL_EXSTYLE = -20

# ── 扩展窗口样式 ──
WS_EX_TOPMOST = 0x00000008
WS_EX_LAYERED = 0x00080000
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_TRANSPARENT = 0x00000020
WS_EX_APPWINDOW = 0x00040000

# ── SetLayeredWindowAttributes ──
LWA_ALPHA = 0x00000002
LWA_COLORKEY = 0x00000001

# ── SetWindowPos ──
user32.SetWindowPos.restype = wintypes.BOOL
user32.SetWindowPos.argtypes = [
    wintypes.HWND, wintypes.HWND,
    ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    ctypes.c_uint,
]

# ── GetWindowLongW / SetWindowLongW ──
user32.GetWindowLongW.restype = ctypes.c_long
user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]

user32.SetWindowLongW.restype = ctypes.c_long
user32.SetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_long]

# ── SetPropW / GetPropW / RemovePropW ──
user32.SetPropW.restype = wintypes.BOOL
user32.SetPropW.argtypes = [wintypes.HWND, wintypes.LPCWSTR, wintypes.HANDLE]

user32.GetPropW.restype = wintypes.HANDLE
user32.GetPropW.argtypes = [wintypes.HWND, wintypes.LPCWSTR]

user32.RemovePropW.restype = wintypes.HANDLE
user32.RemovePropW.argtypes = [wintypes.HWND, wintypes.LPCWSTR]

# ── SetLayeredWindowAttributes ──
user32.SetLayeredWindowAttributes.restype = wintypes.BOOL
user32.SetLayeredWindowAttributes.argtypes = [
    wintypes.HWND, wintypes.COLORREF, wintypes.BYTE, wintypes.DWORD,
]

# ── GetLayeredWindowAttributes ──
user32.GetLayeredWindowAttributes.restype = wintypes.BOOL
user32.GetLayeredWindowAttributes.argtypes = [
    wintypes.HWND,
    ctypes.POINTER(wintypes.COLORREF),
    ctypes.POINTER(wintypes.BYTE),
    ctypes.POINTER(wintypes.DWORD),
]

# ── RegisterHotKey / UnregisterHotKey ──
# MOD_CONTROL = 0x0002, MOD_WIN = 0x0008, MOD_ALT = 0x0001, MOD_SHIFT = 0x0004
MOD_CONTROL = 0x0002
MOD_WIN = 0x0008
MOD_ALT = 0x0001
MOD_SHIFT = 0x0004
MOD_NOREPEAT = 0x4000

user32.RegisterHotKey.restype = wintypes.BOOL
user32.RegisterHotKey.argtypes = [
    wintypes.HWND, ctypes.c_int, ctypes.c_uint, ctypes.c_uint,
]
user32.UnregisterHotKey.restype = wintypes.BOOL
user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]

# ── 窗口查询 ──
user32.IsWindow.restype = wintypes.BOOL
user32.IsWindow.argtypes = [wintypes.HWND]

user32.IsWindowVisible.restype = wintypes.BOOL
user32.IsWindowVisible.argtypes = [wintypes.HWND]

user32.IsIconic.restype = wintypes.BOOL
user32.IsIconic.argtypes = [wintypes.HWND]

user32.GetWindowRect.restype = wintypes.BOOL
user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]

user32.GetForegroundWindow.restype = wintypes.HWND
user32.GetForegroundWindow.argtypes = []

user32.GetWindowTextLengthW.restype = ctypes.c_int
user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]

user32.GetWindowTextW.restype = ctypes.c_int
user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]

user32.GetWindowThreadProcessId.restype = wintypes.DWORD
user32.GetWindowThreadProcessId.argtypes = [
    wintypes.HWND,
    ctypes.POINTER(wintypes.DWORD),
]

# ── GetLastError ──
kernel32.GetLastError.restype = wintypes.DWORD

# ── GetWindow (用于查找根窗口) ──
GW_OWNER = 4
user32.GetWindow.restype = wintypes.HWND
user32.GetWindow.argtypes = [wintypes.HWND, ctypes.c_uint]

# ── Psapi ──
psapi = ctypes.windll.psapi
psapi.GetModuleBaseNameW.restype = wintypes.DWORD
psapi.GetModuleBaseNameW.argtypes = [
    wintypes.HANDLE, wintypes.HMODULE, wintypes.LPWSTR, wintypes.DWORD,
]

# ── PROP 常量 ──
PINNED_PROP_NAME = "TongluvWindowPinned"

# ── WM_HOTKEY ──
WM_HOTKEY = 0x0312

# ── MSG 结构体（用于 NativeEventFilter 解析 WM_HOTKEY）────
# Windows MSG 在 64 位有 4 字节对齐填充，需分别定义


class _MSG(ctypes.Structure):
    pass


if ctypes.sizeof(ctypes.c_void_p) == 8:
    # 64-bit Windows: hwnd(8) + message(4) + pad(4) + wParam(8) + lParam(8) = 32
    _MSG._fields_ = [
        ("hwnd", wintypes.HWND),
        ("message", wintypes.UINT),
        ("_pad_", wintypes.UINT),
        ("wParam", wintypes.WPARAM),
        ("lParam", wintypes.LPARAM),
    ]
else:
    # 32-bit Windows: hwnd(4) + message(4) + wParam(4) + lParam(4) = 16
    _MSG._fields_ = [
        ("hwnd", wintypes.HWND),
        ("message", wintypes.UINT),
        ("wParam", wintypes.WPARAM),
        ("lParam", wintypes.LPARAM),
    ]

# ═══════════════════════════════════════════════════════════════
# DPI 辅助
# ═══════════════════════════════════════════════════════════════

def _get_dpr() -> float:
    """获取当前主屏的 device pixel ratio。"""
    app = QApplication.instance()
    if app:
        screen = app.primaryScreen()
        if screen:
            return screen.devicePixelRatio()
    return 1.0


def _get_window_rect_logical(hwnd: int) -> tuple[float, float, float, float] | None:
    """
    获取窗口在 Qt 逻辑坐标下的矩形。
    返回 (left, top, right, bottom) 或 None。
    """
    if not user32.IsWindow(hwnd):
        return None
    rect = wintypes.RECT()
    if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
        return None
    dpr = _get_dpr()
    return (rect.left / dpr, rect.top / dpr,
            rect.right / dpr, rect.bottom / dpr)


# ═══════════════════════════════════════════════════════════════
# PinBorder — 钉住窗口的彩色边框覆盖层
# ═══════════════════════════════════════════════════════════════

class PinBorder(QWidget):
    """
    在被钉窗口周围绘制彩色圆角矩形边框。

    关键设计（参考 PowerToys WindowBorder）：
    - 边框窗口位于被钉窗口**后方**（z-order），不遮挡交互
    - WA_TransparentForMouseEvents：点击穿透
    - Tool + FramelessWindowHint：不在任务栏出现

    注意：虽然设置了 WindowStaysOnTopHint 保持边框在普通窗口上方，
    但 pin_window() 会通过 SetWindowPos 将边框精确放在目标窗口后方。
    """

    def __init__(self, thickness: int, color: QColor, opacity_pct: int):
        super().__init__(None)
        self._thickness = thickness
        self._color = QColor(color)
        self._opacity_pct = opacity_pct
        self._is_visible = False

        # WS_EX_TOOLWINDOW 避免在任务栏出现；WS_EX_TOPMOST 保持层次
        # WS_EX_TRANSPARENT 确保点击穿透到下层窗口
        self.setWindowFlags(
            Qt.FramelessWindowHint |
            Qt.WindowStaysOnTopHint |
            Qt.Tool
        )
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)

    def pin_behind(self, target_hwnd: int):
        """
        将边框窗口放置到目标窗口**后方**（z-order）。
        这样边框不会遮挡目标窗口，用户可以正常操作被钉窗口。

        调用时机：pin_window() 创建边框后立即调用。
        每次更新位置时也应调用以维持正确的 z-order。
        """
        border_hwnd = int(self.winId())
        if not border_hwnd or not target_hwnd:
            return
        # SetWindowPos: hWndInsertAfter=target_hwnd 表示放在该窗口之后（z-order 下方）
        user32.SetWindowPos(
            wintypes.HWND(border_hwnd),
            wintypes.HWND(target_hwnd),
            0, 0, 0, 0,
            SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE,
        )

    def update_position(self, left: int, top: int, width: int, height: int):
        """
        更新边框位置和尺寸（参数为逻辑像素）。
        Qt 已启用高 DPI 缩放，move() / setFixedSize() 接受逻辑像素。
        """
        t = self._thickness
        self.move(int(left) - t, int(top) - t)
        self.setFixedSize(int(width) + 2 * t, int(height) + 2 * t)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        t = self._thickness
        w, h = self.width(), self.height()

        # 半透明填充底色（让边框更显眼但不遮挡）
        alpha = int(self._opacity_pct * 255 / 100 * 0.08)
        bg = QColor(self._color.red(), self._color.green(), self._color.blue(), alpha)
        painter.setBrush(QBrush(bg))
        painter.setPen(Qt.NoPen)
        painter.drawRoundedRect(
            QRectF(t * 0.5, t * 0.5, w - t, h - t), 6, 6,
        )

        # 边框描边（双层：外模糊光晕 + 内实色）
        outer = QColor(self._color.red(), self._color.green(),
                       self._color.blue(), int(self._opacity_pct * 255 / 100 * 0.5))
        inner = QColor(self._color.red(), self._color.green(),
                       self._color.blue(), int(self._opacity_pct * 255 / 100))

        half = t / 2
        # 外层（稍粗、半透明光晕）
        pen_outer = QPen(outer, t)
        pen_outer.setJoinStyle(Qt.RoundJoin)
        painter.setPen(pen_outer)
        painter.setBrush(Qt.NoBrush)
        painter.drawRoundedRect(
            QRectF(half, half, w - t, h - t), 6, 6,
        )

        # 内层（细、实色描边线）
        pen_inner = QPen(inner, max(1.5, t * 0.4))
        pen_inner.setJoinStyle(Qt.RoundJoin)
        painter.setPen(pen_inner)
        painter.drawRoundedRect(
            QRectF(half, half, w - t, h - t), 6, 6,
        )

        painter.end()

    def show_border(self):
        if not self._is_visible:
            self.show()
            self._is_visible = True

    def hide_border(self):
        if self._is_visible:
            self.hide()
            self._is_visible = False


# ═══════════════════════════════════════════════════════════════
# WindowPinner — 窗口置顶管理器
# ═══════════════════════════════════════════════════════════════

DEFAULT_CONFIG = {
    "enabled": True,
    "hotkey_pin": "ctrl+t",          # 默认 Ctrl+T（与 PowerToys 一致）
    "frame_enabled": True,
    "frame_color": "#0080ff",
    "frame_thickness": 12,
    "frame_opacity": 90,
    "enable_sound": False,
    "excluded_apps": [],
}


class WindowPinner(QObject):
    """
    窗口置顶管理器。

    用法:
        pinner = WindowPinner(parent=self_pet_window)
        pinner.pinned.connect(on_pinned)
        pinner.unpinned.connect(on_unpinned)

        # 在 tick 循环中:
        pinner.poll_pinned_windows()

        # 退出时:
        pinner.cleanup()
    """

    pinned = pyqtSignal(int)          # hwnd
    unpinned = pyqtSignal(int)        # hwnd
    hotkey_toggle_triggered = pyqtSignal()  # pin/unpin foreground

    # 热键 ID 常量（RegisterHotKey 用）
    _HK_ID_PIN = 1

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self._config = self._load_config()
        # hwnd -> {"border": PinBorder, "saved_topmost": bool,
        #           "saved_layered": bool, "saved_alpha": int,
        #           "used_colorkey": bool, "colorkey": int}
        self._pinned: dict[int, dict] = {}
        self._own_hwnd: int | None = None
        self._dpr: float = _get_dpr()
        self._filter_installed = False
        self._hotkey_listener = None
        self._last_toggle_time = 0.0          # 防抖：避免双路径重复触发
        self._reg_hotkeys_ok: set[str] = set()  # RegisterHotKey 成功的热键名

        if self._config.get("enabled", True):
            QTimer.singleShot(500, self._register_hotkeys)

    # ── 配置管理 ─────────────────────────────────────────────────

    @staticmethod
    def _config_path() -> str:
        from src.user_data import get_user_file
        return get_user_file("pinner_config.json")

    @classmethod
    def _load_config(cls) -> dict:
        path = cls._config_path()
        merged = dict(DEFAULT_CONFIG)
        if os.path.exists(path):
            try:
                with open(path, "r", encoding="utf-8") as f:
                    saved = json.load(f)
                if isinstance(saved, dict):
                    merged.update({k: v for k, v in saved.items()
                                   if k in DEFAULT_CONFIG})
            except Exception:
                pass
        return merged

    def save_config(self):
        try:
            with open(self._config_path(), "w", encoding="utf-8") as f:
                json.dump(self._config, f, ensure_ascii=False, indent=2)
        except Exception:
            pass

    # ═══════════════════════════════════════════════════════════════
    # 热键注册（双路径：RegisterHotKey + pynput）
    # ═══════════════════════════════════════════════════════════════

    # 热键字符串 → (modifiers, vk_code) 映射
    _VK_MAP = {
        "=": 0xBB,   # VK_OEM_PLUS
        "-": 0xBD,   # VK_OEM_MINUS
    }

    def _parse_hotkey(self, s: str) -> tuple[int, int]:
        """
        将 'ctrl+t' 转为 (modifiers, vk_code)。
        返回 (0, 0) 表示解析失败。
        """
        parts = [p.strip() for p in s.lower().replace(" ", "").split("+")]
        mod = 0
        vk = 0
        for p in parts:
            if p == "ctrl":
                mod |= MOD_CONTROL
            elif p in ("win", "cmd", "super"):
                mod |= MOD_WIN
            elif p == "alt":
                mod |= MOD_ALT
            elif p == "shift":
                mod |= MOD_SHIFT
            elif p in self._VK_MAP:
                vk = self._VK_MAP[p]
                if vk == 0:
                    return (0, 0)
            elif len(p) == 1:
                vk = ord(p.upper())
            else:
                return (0, 0)
        if vk == 0:
            return (0, 0)
        return (mod, vk)

    def _register_hotkeys(self):
        """
        双路径热键注册：
        1. RegisterHotKey（Win32 API）→ 经 Qt nativeEvent 收取 → 主线程安全
        2. pynput GlobalHotKeys → 后台线程 → 信号转发到主线程

        路径 1 是主力；路径 2 兜底。
        """
        # ── 路径 1：RegisterHotKey ──
        pet_hwnd = self._get_pet_hwnd()
        reg_count = 0
        if pet_hwnd:
            key_str = self._config.get("hotkey_pin", "ctrl+t")
            mods, vk = self._parse_hotkey(key_str)
            if mods != 0 and vk != 0:
                result = user32.RegisterHotKey(
                    wintypes.HWND(pet_hwnd),
                    self._HK_ID_PIN,
                    ctypes.c_uint(mods | MOD_NOREPEAT),
                    ctypes.c_uint(vk),
                )
                if result:
                    reg_count += 1
                    self._reg_hotkeys_ok.add("hotkey_pin")
                    print(f"[WindowPinner] RegisterHotKey: {key_str} (id={self._HK_ID_PIN})")
                else:
                    err = kernel32.GetLastError()
                    print(f"[WindowPinner] RegisterHotKey 失败: {key_str} (错误 {err})")

        if reg_count > 0:
            self._filter_installed = True
            if not _is_native_filter_installed(self):
                _install_native_filter(self)
            print(f"[WindowPinner] RegisterHotKey 已注册")
        else:
            print("[WindowPinner] RegisterHotKey 未注册，回退到 pynput")

        # ── 路径 2：pynput 兜底 ──
        self._register_pynput_hotkeys()

    def _register_pynput_hotkeys(self):
        """pynput GlobalHotKeys 兜底热键监听。"""
        try:
            from pynput.keyboard import GlobalHotKeys
        except ImportError:
            print("[WindowPinner] pynput 不可用，跳过热键注册")
            return

        # 解析配置中的热键字符串为 pynput 格式
        def _to_pynput(s: str) -> str:
            parts = s.lower().replace(" ", "").split("+")
            tokens = []
            for p in parts:
                if p == "ctrl":
                    tokens.append("<ctrl>")
                elif p in ("win", "cmd", "super"):
                    tokens.append("<cmd>")
                elif p == "alt":
                    tokens.append("<alt>")
                elif p == "shift":
                    tokens.append("<shift>")
                elif p == "=":
                    tokens.append("=")
                elif p == "-":
                    tokens.append("-")
                elif len(p) == 1:
                    tokens.append(p)
                else:
                    tokens.append(f"<{p}>")
            return "+".join(tokens)

        hotkey_map = {}
        pin_key = "hotkey_pin"
        pin_str = _to_pynput(self._config.get(pin_key, "ctrl+t"))

        # 跳过 RegisterHotKey 已成功的热键，避免双路径重复触发
        if pin_str and pin_key not in self._reg_hotkeys_ok:
            hotkey_map[pin_str] = self._on_hotkey_pin_thread
            print(f"[WindowPinner] pynput 热键: {self._config.get(pin_key)} → {pin_str}")

        if not hotkey_map:
            print("[WindowPinner] 无有效 pynput 热键配置")
            return

        # 停止旧监听器
        self._stop_pynput()

        try:
            self._hotkey_listener = GlobalHotKeys(hotkey_map)
            self._hotkey_listener.start()
            print("[WindowPinner] pynput GlobalHotKeys 已启动")
        except Exception as e:
            print(f"[WindowPinner] pynput 启动失败: {e}")

    def _stop_pynput(self):
        """停止 pynput 热键监听器。"""
        if self._hotkey_listener is not None:
            try:
                self._hotkey_listener.stop()
            except Exception:
                pass
            self._hotkey_listener = None

    def _on_hotkey_pin_thread(self):
        """pynput 后台线程回调 → 信号到主线程。"""
        self.hotkey_toggle_triggered.emit()

    def handle_native_event(self, msg_ptr: int) -> bool:
        """
        处理 Qt nativeEvent，拦截 WM_HOTKEY 消息。
        由 PetWindow.nativeEvent 调用。
        """
        if not self._filter_installed:
            return False
        try:
            msg = ctypes.cast(ctypes.c_void_p(msg_ptr), ctypes.POINTER(_MSG)).contents
        except Exception:
            return False

        if msg.message != WM_HOTKEY:
            return False

        if msg.wParam == self._HK_ID_PIN:
            self.hotkey_toggle_triggered.emit()
            return True
        return False

    def _unregister_hotkeys(self):
        """反注册所有热键（RegisterHotKey + pynput）。"""
        hwnd = self._get_pet_hwnd()
        if hwnd:
            user32.UnregisterHotKey(wintypes.HWND(hwnd), self._HK_ID_PIN)
        self._stop_pynput()

    def _get_pet_hwnd(self) -> int:
        """获取宠物窗口的 HWND。"""
        if self._own_hwnd:
            return self._own_hwnd
        p = self.parent()
        if p is not None and hasattr(p, 'winId'):
            return int(p.winId())
        return 0

    # ── 置顶/取消置顶核心逻辑 ────────────────────────────────────

    def set_own_hwnd(self, hwnd: int):
        """设置宠物自身窗口句柄，用于排除自身。"""
        self._own_hwnd = hwnd

    def toggle_pin_for_foreground(self):
        """钉住或取消钉住当前前台窗口。带防抖，避免双热键路径重复触发。"""
        now = time.time()
        if now - self._last_toggle_time < 0.5:  # 500ms 内重复触发 → 忽略
            return
        self._last_toggle_time = now

        hwnd_value = user32.GetForegroundWindow()
        hwnd = int(hwnd_value) if hwnd_value else 0
        if not hwnd or not user32.IsWindow(hwnd):
            return
        if self.is_pinned(hwnd):
            self.unpin_window(hwnd)
        else:
            self.pin_window(hwnd)

    def pin_window(self, hwnd: int) -> bool:
        """钉住指定窗口。返回是否成功。"""
        if self.is_pinned(hwnd):
            return True
        if not user32.IsWindow(hwnd):
            return False
        if hwnd == self._own_hwnd:
            return False
        if self._is_excluded(hwnd):
            return False

        # 保存原始置顶状态
        ex_style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        saved = {
            "saved_topmost": bool(ex_style & WS_EX_TOPMOST),
        }

        # 设置置顶
        result = user32.SetWindowPos(
            wintypes.HWND(hwnd),
            HWND_TOPMOST,
            0, 0, 0, 0,
            SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE,
        )

        if not result:
            err = kernel32.GetLastError()
            if err == 5:  # ERROR_ACCESS_DENIED — 提权窗口
                return False
            return False

        # 标记属性
        user32.SetPropW(wintypes.HWND(hwnd), PINNED_PROP_NAME,
                        wintypes.HANDLE(1))

        # 创建边框
        entry = saved  # type: dict
        entry["border"] = None

        if self._config.get("frame_enabled", True):
            color = QColor(self._config.get("frame_color", "#0080ff"))
            thickness = self._config.get("frame_thickness", 12)
            opacity = self._config.get("frame_opacity", 90)
            border = PinBorder(thickness, color, opacity)
            self._position_border(border, hwnd)
            border.show_border()
            # ★ 关键：将边框放到目标窗口后方（参考 PowerToys WindowBorder::Init）
            border.pin_behind(hwnd)
            entry["border"] = border

        self._pinned[hwnd] = entry
        self.pinned.emit(hwnd)
        return True

    def unpin_window(self, hwnd: int) -> bool:
        """取消钉住指定窗口。返回是否成功。"""
        if not self.is_pinned(hwnd):
            return True

        entry = self._pinned.pop(hwnd)

        # 恢复 z-order
        if not entry["saved_topmost"]:
            user32.SetWindowPos(
                wintypes.HWND(hwnd),
                HWND_NOTOPMOST,
                0, 0, 0, 0,
                SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE,
            )

        # 移除属性
        user32.RemovePropW(wintypes.HWND(hwnd), PINNED_PROP_NAME)

        # 销毁边框
        border = entry.get("border")
        if border is not None:
            border.hide_border()
            border.deleteLater()

        self.unpinned.emit(hwnd)
        return True

    def is_pinned(self, hwnd: int) -> bool:
        return hwnd in self._pinned

    def get_pinned_count(self) -> int:
        return len(self._pinned)

    def get_pinned_hwnds(self) -> list[int]:
        return list(self._pinned.keys())

    # ── 热键重新配置 ─────────────────────────────────────────────

    def reconfigure_hotkey(self, new_hotkey: str):
        """供外部调用：更新置顶热键并立即生效。"""
        old = self._config.get("hotkey_pin", "")
        if new_hotkey == old:
            return
        # 验证新热键是否可解析
        mods, vk = self._parse_hotkey(new_hotkey)
        if mods == 0 or vk == 0:
            print(f"[WindowPinner] 无效热键格式: {new_hotkey}")
            return
        # 停止旧热键
        self._unregister_hotkeys()
        self._reg_hotkeys_ok.clear()
        # 更新配置
        self._config["hotkey_pin"] = new_hotkey
        self.save_config()
        # 重新注册
        self._register_hotkeys()
        print(f"[WindowPinner] 热键已更新: {old} → {new_hotkey}")

    # ── 逐帧轮询 ─────────────────────────────────────────────────

    def poll_pinned_windows(self):
        """逐帧调用：检查所有被钉窗口的状态并同步边框位置。"""
        self._dpr = _get_dpr()

        to_remove = []
        for hwnd, entry in list(self._pinned.items()):
            # 窗口已销毁
            if not user32.IsWindow(hwnd):
                to_remove.append(hwnd)
                continue

            border = entry.get("border")
            if border is None:
                continue

            # 最小化 → 隐藏边框
            if user32.IsIconic(hwnd):
                if border._is_visible:
                    border.hide_border()
                continue

            # 不可见 → 隐藏边框
            if not user32.IsWindowVisible(hwnd):
                if border._is_visible:
                    border.hide_border()
                continue

            # 检查置顶标志是否被其他程序覆盖
            ex_style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
            if not (ex_style & WS_EX_TOPMOST):
                # 重新置顶
                user32.SetWindowPos(
                    wintypes.HWND(hwnd),
                    HWND_TOPMOST,
                    0, 0, 0, 0,
                    SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE,
                )

            # 正常状态 → 更新位置并显示
            self._position_border(border, hwnd)
            # ★ 每次更新位置后重新放置到目标后方
            border.pin_behind(hwnd)
            if not border._is_visible:
                border.show_border()

        # 清理已销毁的窗口
        for hwnd in to_remove:
            entry = self._pinned.pop(hwnd, None)
            if entry:
                border = entry.get("border")
                if border is not None:
                    border.hide_border()
                    border.deleteLater()
                self.unpinned.emit(hwnd)

    def _position_border(self, border: PinBorder, hwnd: int):
        """根据目标窗口位置更新边框。"""
        rect_logical = _get_window_rect_logical(hwnd)
        if rect_logical is None:
            return
        left, top, right, bottom = rect_logical
        border.update_position(
            int(left), int(top),
            int(right - left), int(bottom - top),
        )

    # ── 排除列表 ─────────────────────────────────────────────────

    def _is_excluded(self, hwnd: int) -> bool:
        """检查窗口是否被排除（不可钉住）。"""
        if hwnd == self._own_hwnd:
            return True

        proc_name = self._get_process_name(hwnd)
        if not proc_name:
            return False

        excluded = self._config.get("excluded_apps", [])
        if not excluded:
            return False

        proc_lower = proc_name.lower()
        proc_base = os.path.splitext(proc_lower)[0]
        for exc in excluded:
            e_lower = exc.lower()
            if e_lower in proc_lower or e_lower in proc_base:
                return True
        return False

    @staticmethod
    def _get_process_name(hwnd: int) -> str | None:
        """获取窗口所属进程的可执行文件名。"""
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(
            wintypes.HWND(hwnd),
            ctypes.byref(pid),
        )
        if not pid.value:
            return None

        PROCESS_QUERY_INFORMATION = 0x0400
        PROCESS_VM_READ = 0x0010
        h_process = kernel32.OpenProcess(
            PROCESS_QUERY_INFORMATION | PROCESS_VM_READ,
            False, pid.value,
        )
        if not h_process:
            return None

        try:
            buf = ctypes.create_unicode_buffer(260)
            length = psapi.GetModuleBaseNameW(
                h_process, None, buf, 260,
            )
            if length > 0:
                return buf.value
            return None
        finally:
            kernel32.CloseHandle(h_process)

    # ── 启用/禁用 ────────────────────────────────────────────────

    @property
    def enabled(self) -> bool:
        return self._config.get("enabled", True)

    @enabled.setter
    def enabled(self, value: bool):
        self._config["enabled"] = value
        if value:
            QTimer.singleShot(100, self._register_hotkeys)
        else:
            self._unregister_hotkeys()
        self.save_config()

    def toggle_enabled(self):
        """开关置顶管理功能。"""
        self.enabled = not self.enabled

    def unpin_all(self):
        """取消所有被钉住的窗口。"""
        for hwnd in list(self._pinned.keys()):
            self.unpin_window(hwnd)

    # ── 清理 ────────────────────────────────────────────────────

    def cleanup(self):
        """停止热键监听、清理所有边框。退出时调用。"""
        self._unregister_hotkeys()
        _uninstall_native_filter(self)
        self._filter_installed = False
        # 销毁边框但不取消钉住（用户可能还想让窗口保持置顶）
        for entry in self._pinned.values():
            border = entry.get("border")
            if border is not None:
                border.hide_border()
                border.deleteLater()
            entry["border"] = None
        self.save_config()


# ═══════════════════════════════════════════════════════════════
# Qt NativeEventFilter — 全局拦截 WM_HOTKEY
# ═══════════════════════════════════════════════════════════════

# 全局注册表，避免 QAbstractNativeEventFilter 被 GC 回收
_native_filters: dict[int, object] = {}


class _PinnerNativeFilter:
    """轻量级 native event filter，把 WM_HOTKEY 转发到 WindowPinner。"""

    def __init__(self, pinner: WindowPinner):
        self._pinner = pinner

    def __call__(self, event_type, message):
        try:
            ptr = int(message)
        except (TypeError, ValueError):
            return False, 0
        if self._pinner.handle_native_event(ptr):
            return True, 0
        return False, 0


def _install_native_filter(pinner: WindowPinner):
    """安装 native event filter（通过 QApplication 全局拦截）。"""
    from PyQt5.QtCore import QAbstractNativeEventFilter

    class _Filter(QAbstractNativeEventFilter):
        def __init__(self, p):
            super().__init__()
            self._p = p

        def nativeEventFilter(self, eventType, message):
            return self._p(eventType, message)

    app = QApplication.instance()
    if app is None:
        return

    obj_id = id(pinner)
    if obj_id in _native_filters:
        return

    handler = _PinnerNativeFilter(pinner)
    filt = _Filter(handler)
    app.installNativeEventFilter(filt)
    _native_filters[obj_id] = filt  # 保持引用防 GC


def _is_native_filter_installed(pinner: WindowPinner) -> bool:
    return id(pinner) in _native_filters


def _uninstall_native_filter(pinner: WindowPinner):
    """卸载 native event filter。"""
    obj_id = id(pinner)
    filt = _native_filters.pop(obj_id, None)
    if filt is None:
        return
    app = QApplication.instance()
    if app:
        try:
            app.removeNativeEventFilter(filt)
        except Exception:
            pass
