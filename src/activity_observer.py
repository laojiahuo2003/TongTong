"""
活动感知模块 — 窗口检测 + 输入分类 + 活动统计。

职责：
  1. 活跃窗口检测：通过 ctypes 调用 Win32 API，获取当前前台窗口标题和进程名
  2. 输入内容分类：本地环形缓冲区，按字符特征分类（写代码/写中文/聊天等）
  3. 活动统计：汇总最近一段时间的活动强度

透明模式：窗口标题和进程名直接发给 LLM 做准确感知。
按键内容仍只在本地做字符特征统计，不发送原始按键。
"""
from collections import deque
from dataclasses import dataclass, field
import ctypes
from ctypes import wintypes
import time
import os

# ══════════════════════════════════════════════════════════════════════
#  Win32 API 声明（ctypes，无 pywin32 依赖）
# ══════════════════════════════════════════════════════════════════════
_user32 = ctypes.windll.user32
_kernel32 = ctypes.windll.kernel32

# GetForegroundWindow
_user32.GetForegroundWindow.restype = wintypes.HWND
# GetWindowTextLengthW
_user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
_user32.GetWindowTextLengthW.restype = ctypes.c_int
# GetWindowTextW
_user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
_user32.GetWindowTextW.restype = ctypes.c_int
# GetWindowThreadProcessId
_user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
_user32.GetWindowThreadProcessId.restype = wintypes.DWORD


def _get_active_window_title() -> str:
    """获取当前前台窗口标题（仅用于本地分类，不对外暴露）。"""
    hwnd = _user32.GetForegroundWindow()
    if not hwnd:
        return ""
    length = _user32.GetWindowTextLengthW(hwnd)
    if length == 0:
        return ""
    buf = ctypes.create_unicode_buffer(length + 1)
    _user32.GetWindowTextW(hwnd, buf, length + 1)
    return buf.value


def _get_active_process_name() -> str:
    """获取当前前台窗口所属进程名（仅用于本地分类，不对外暴露）。"""
    hwnd = _user32.GetForegroundWindow()
    if not hwnd:
        return ""
    pid = wintypes.DWORD()
    _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    if not pid.value:
        return ""

    # 使用 PROCESS_QUERY_INFORMATION | PROCESS_VM_READ 打开进程
    PROCESS_QUERY_INFORMATION = 0x0400
    PROCESS_VM_READ = 0x0010
    h_process = _kernel32.OpenProcess(PROCESS_QUERY_INFORMATION | PROCESS_VM_READ, False, pid.value)
    if not h_process:
        return ""

    try:
        # GetModuleBaseNameW 需要 psapi.dll
        psapi = ctypes.windll.psapi
        buf = ctypes.create_unicode_buffer(260)
        psapi.GetModuleBaseNameW(h_process, None, buf, 260)
        return buf.value.lower()
    except Exception:
        return ""
    finally:
        _kernel32.CloseHandle(h_process)


# ══════════════════════════════════════════════════════════════════════
#  应用分类
# ══════════════════════════════════════════════════════════════════════

# 进程名 → 应用类别映射（全小写）
_PROCESS_CATEGORY: dict[str, str] = {
    # coding
    "code.exe": "coding",           # VS Code
    "cursor.exe": "coding",
    "idea64.exe": "coding",         # IntelliJ IDEA
    "pycharm64.exe": "coding",
    "webstorm64.exe": "coding",
    "goland64.exe": "coding",
    "clion64.exe": "coding",
    "studio64.exe": "coding",       # Android Studio
    "devenv.exe": "coding",         # Visual Studio
    "notepad++.exe": "coding",
    "sublime_text.exe": "coding",
    "atom.exe": "coding",
    "vim.exe": "coding",
    "gvim.exe": "coding",
    "nvim.exe": "coding",
    "nvim-qt.exe": "coding",
    "code-insiders.exe": "coding",
    "windsurf.exe": "coding",
    "trae.exe": "coding",
    "trae-cn.exe": "coding",
    "eclipse.exe": "coding",
    "xcode.exe": "coding",
    # browsing
    "chrome.exe": "browsing",
    "msedge.exe": "browsing",
    "firefox.exe": "browsing",
    "brave.exe": "browsing",
    "opera.exe": "browsing",
    "iexplore.exe": "browsing",
    # terminal
    "windowsterminal.exe": "terminal",
    "cmd.exe": "terminal",
    "powershell.exe": "terminal",
    "pwsh.exe": "terminal",
    "alacritty.exe": "terminal",
    "wezterm-gui.exe": "terminal",
    "conhost.exe": "terminal",
    # chatting
    "wechat.exe": "chatting",
    "weixin.exe": "chatting",
    "discord.exe": "chatting",
    "slack.exe": "chatting",
    "telegram.exe": "chatting",
    "qq.exe": "chatting",
    "dingtalk.exe": "chatting",
    "feishu.exe": "chatting",
    "lark.exe": "chatting",
    "teams.exe": "chatting",
    # writing
    "winword.exe": "writing",
    "word.exe": "writing",
    "typora.exe": "writing",
    "obsidian.exe": "writing",
    "notion.exe": "writing",
    "wps.exe": "writing",
    "wpp.exe": "writing",
    "excel.exe": "writing",
    # designing
    "figma.exe": "designing",
    "photoshop.exe": "designing",
    "illustrator.exe": "designing",
    "afterfx.exe": "designing",
    "inkscape.exe": "designing",
    "gimp-2.10.exe": "designing",
    # gaming
    "steam.exe": "gaming",
    # file_mgmt
    "explorer.exe": "file_mgmt",
    "totalcmd64.exe": "file_mgmt",
    "totalcmd.exe": "file_mgmt",
}

# 窗口标题关键词 → 类别（补充识别，优先级高于进程名匹配）
_TITLE_KEYWORDS: list[tuple[str, str]] = [
    ("visual studio code", "coding"),
    ("intellij idea", "coding"),
    ("pycharm", "coding"),
    ("github", "coding"),
    ("gitlab", "coding"),
    ("stack overflow", "coding"),
    ("bilibili", "browsing"),
    ("youtube", "browsing"),
    ("百度", "browsing"),
    ("google", "browsing"),
    ("微信", "chatting"),
    ("wechat", "chatting"),
    ("discord", "chatting"),
    ("terminal", "terminal"),
    ("powershell", "terminal"),
    ("命令提示符", "terminal"),
    ("word", "writing"),
    ("wps", "writing"),
    ("excel", "writing"),
    ("notion", "writing"),
    ("obsidian", "writing"),
    ("figma", "designing"),
    ("photoshop", "designing"),
    ("文件资源管理器", "file_mgmt"),
    ("file explorer", "file_mgmt"),
]


def classify_active_app() -> str:
    """返回当前前台应用类别标签。"""
    proc = _get_active_process_name()
    title = _get_active_window_title().lower()

    # 1. 窗口标题关键词匹配
    for kw, cat in _TITLE_KEYWORDS:
        if kw in title:
            return cat

    # 2. 进程名精确匹配
    if proc in _PROCESS_CATEGORY:
        return _PROCESS_CATEGORY[proc]

    # 3. 进程名模糊匹配（不含扩展名的部分）
    proc_base = os.path.splitext(proc)[0] if '.' in proc else proc
    for pname, cat in _PROCESS_CATEGORY.items():
        pname_base = os.path.splitext(pname)[0] if '.' in pname else pname
        if pname_base in proc_base or proc_base in pname_base:
            return cat

    return "other"


# ══════════════════════════════════════════════════════════════════════
#  输入内容分类（本地环形缓冲区）
# ══════════════════════════════════════════════════════════════════════

# 代码特征字符
_CODE_CHARS = set("{}()[];=<>+-*/%&|^!~?:.,\\\"'`@#$")
# 方向键/导航键名（pynput 的 key 名称）
_NAV_KEYS = {"Key.up", "Key.down", "Key.left", "Key.right",
             "Key.page_up", "Key.page_down", "Key.home", "Key.end",
             "Key.tab", "Key.esc"}


@dataclass
class TextActivityBuffer:
    """本地环形缓冲区：统计最近按键的字符特征，推测用户在做什么。

    绝不保存连续可读文本，只保存字符类别统计。
    """
    max_len: int = 200  # 最多保留最近 200 个键的统计

    _chars: deque = field(default_factory=deque)     # 最近按下的普通字符
    _nav_count: int = 0                               # 最近方向键/导航键次数
    _enter_count: int = 0                             # 最近回车次数
    _total_count: int = 0                             # 总按键数（包括功能键）

    def feed(self, key_name: str):
        """喂入一个按键事件（来自 pynput 的 key 名称或字符）。"""
        self._total_count += 1

        # 方向键 / 导航键
        if key_name in _NAV_KEYS:
            self._nav_count += 1
            self._trim()
            return

        # 回车
        if key_name in ("Key.enter", "\r", "\n"):
            self._enter_count += 1
            self._trim()
            return

        # 功能键不计入字符分析
        if key_name.startswith("Key."):
            self._trim()
            return

        # 普通字符（单个 Unicode 字符）
        if len(key_name) == 1:
            self._chars.append(key_name)
        # 某些特殊键名可能是多字符（如 "ctrl_l"），作为功能键跳过，但已在上面处理

        self._trim()

    def _trim(self):
        """保持缓冲区大小在限制内。"""
        while len(self._chars) > self.max_len:
            self._chars.popleft()
        # 定期清理计数器（每 200 个按键重置一次滑动窗口的统计）
        if self._total_count > 500:
            # 保留最近一半的统计数据
            self._total_count //= 2
            self._nav_count //= 2
            self._enter_count //= 2

    def classify(self) -> str:
        """根据缓冲区统计推测当前输入类型。

        Returns:
            "coding" | "chinese_writing" | "english_writing" | "chatting" | "browsing" | "idle"
        """
        total = len(self._chars)
        if total < 5:
            # 太少了，看导航键比例判断
            if self._nav_count > self._enter_count and self._nav_count >= 3:
                return "browsing"
            return "idle"

        # 统计字符类型
        code_count = sum(1 for c in self._chars if c in _CODE_CHARS)
        # 中文 Unicode 范围：基本汉字 一-鿿，扩展 A 㐀-䶿
        chinese_count = sum(1 for c in self._chars if '一' <= c <= '鿿' or '㐀' <= c <= '䶿')
        alpha_count = sum(1 for c in self._chars if c.isalpha())
        space_count = sum(1 for c in self._chars if c in (' ', '\t'))

        code_ratio = code_count / total
        chinese_ratio = chinese_count / total
        alpha_ratio = alpha_count / total

        # 代码特征：符号占比高
        if code_ratio > 0.08:
            return "coding"

        # 中文写作：中文字符占主导
        if chinese_ratio > 0.3:
            return "chinese_writing"

        # 聊天：短句 + 频繁回车
        if self._enter_count >= 2 and total < 80:
            return "chatting"

        # 浏览/导航：大量方向键
        if self._nav_count > total * 0.2:
            return "browsing"

        return "idle"

    def reset(self):
        """清空缓冲区（例如用户长时间空闲后）。"""
        self._chars.clear()
        self._nav_count = 0
        self._enter_count = 0
        self._total_count = 0


# ══════════════════════════════════════════════════════════════════════
#  活动观测器（聚合以上功能，供大脑使用）
# ══════════════════════════════════════════════════════════════════════

@dataclass
class ActivitySnapshot:
    """一段时间内的活动摘要。"""
    active_app: str           # 应用类别标签
    text_activity: str        # 输入内容分类标签
    active_duration_min: float  # 已连续活跃多少分钟
    idle_seconds: float       # 已空闲多少秒
    window_title: str = ""    # 原始窗口标题（发给 LLM）
    process_name: str = ""    # 原始进程名（发给 LLM）


class ActivityObserver:
    """观测老大活动，为感知系统提供高层摘要。"""

    def __init__(self):
        self._buf = TextActivityBuffer()
        self._last_input_time: float = time.time()
        self._active_start_time: float | None = None  # 当前活跃段的起始时间
        self._accumulated_active_min: float = 0.0     # 累积的活跃时长（暂停时保留）
        self._was_active: bool = False
        self._last_app: str = "other"
        self._last_window_title: str = ""
        self._last_process_name: str = ""

    def on_input(self, key_name: str = ""):
        """收到任何输入事件时调用。"""
        now = time.time()
        was_idle = (now - self._last_input_time) > 120  # 之前是否在空闲状态
        self._last_input_time = now

        if key_name:
            self._buf.feed(key_name)

        # 如果之前在空闲，现在恢复活跃，记录新的活跃段起始时间
        if not self._active_start_time:
            self._active_start_time = now

        return was_idle  # 返回是否刚结束一段空闲（用于检测"用户回来了"）

    def update(self):
        """每帧或定期调用，刷新应用类别和原始窗口信息。"""
        self._last_app = classify_active_app()
        self._last_window_title = _get_active_window_title()
        self._last_process_name = _get_active_process_name()

    def snapshot(self) -> ActivitySnapshot:
        """获取当前活动摘要。"""
        now = time.time()
        idle_seconds = now - self._last_input_time

        # 计算连续活跃时长（累积模式：休息时暂停，恢复后继续累加）
        if idle_seconds < 60:  # 1分钟内有输入视为活跃
            if self._active_start_time:
                # 当前活跃时长 = 累积时长 + 本次活跃时长
                current_session_min = (now - self._active_start_time) / 60.0
                active_duration_min = self._accumulated_active_min + current_session_min
            else:
                active_duration_min = self._accumulated_active_min
        else:
            # 空闲中：暂停计时，保存当前累积时长
            if self._active_start_time:
                # 先把本次活跃时长累积起来
                current_session_min = (self._last_input_time - self._active_start_time) / 60.0
                self._accumulated_active_min += current_session_min
                self._active_start_time = None
            active_duration_min = self._accumulated_active_min

        text_act = self._buf.classify()

        # 如果键盘输入很少，但鼠标/窗口切换活跃 → 可能是在浏览
        if text_act == "idle" and idle_seconds < 30 and self._last_app == "browsing":
            text_act = "browsing"

        return ActivitySnapshot(
            active_app=self._last_app,
            text_activity=text_act,
            active_duration_min=active_duration_min,
            idle_seconds=idle_seconds,
            window_title=self._last_window_title,
            process_name=self._last_process_name,
        )

    def reset_active_time(self):
        """重置连续活跃时长（例如休息完成后调用）。"""
        self._accumulated_active_min = 0.0
        self._active_start_time = None

    @property
    def last_input_time(self) -> float:
        return self._last_input_time

    @property
    def idle_seconds(self) -> float:
        """统一的空闲秒数：距离最后一次用户输入的时间。
        所有子系统（睡眠、休息提醒、感知）都从这里读取，不再各自维护。"""
        return time.time() - self._last_input_time

    @property
    def text_buffer(self) -> TextActivityBuffer:
        return self._buf


# ══════════════════════════════════════════════════════════════════════
#  应用类别 → 中文标签（用于 LLM 感知描述）
# ══════════════════════════════════════════════════════════════════════

APP_LABELS = {
    "coding":    "在写代码",
    "browsing":  "在浏览网页",
    "terminal":  "在用终端",
    "chatting":  "在聊天",
    "writing":   "在写文档",
    "designing": "在做设计",
    "gaming":    "在玩游戏",
    "file_mgmt": "在整理文件",
    "other":     "在用电脑",
}

TEXT_ACTIVITY_LABELS = {
    "coding":           "在敲代码",
    "chinese_writing":  "在写中文",
    "chatting":         "在聊天",
    "browsing":         "在浏览",
    "idle":             "没在打字",
}


def describe_activity(snap: ActivitySnapshot) -> str:
    """生成一段简短的中文描述，包含真实窗口信息，适合放入 LLM 感知上下文。"""
    parts = []

    # 空闲状态
    if snap.idle_seconds > 120:
        minutes = int(snap.idle_seconds / 60)
        return f"老大已经离开 {minutes} 分钟了"

    # ── 应用窗口描述（优先使用原始数据）──
    if snap.window_title:
        # 清理标题：strip、限制长度
        title = snap.window_title.strip()
        if len(title) > 60:
            title = title[:57] + "..."

        if snap.process_name:
            # 去掉 .exe 扩展名，首字母大写
            app_name = os.path.splitext(snap.process_name)[0]
            # 常见进程名的友好显示
            _FRIENDLY_NAMES = {
                "code": "VS Code", "msedge": "Edge", "chrome": "Chrome",
                "firefox": "Firefox", "windowsterminal": "Terminal",
                "wechat": "微信", "qq": "QQ", "telegram": "Telegram",
                "explorer": "文件管理器", "photoshop": "Photoshop",
                "notion": "Notion", "obsidian": "Obsidian", "typora": "Typora",
                "figma": "Figma", "winword": "Word", "powershell": "PowerShell",
                "idea64": "IntelliJ IDEA", "pycharm64": "PyCharm",
                "trae": "Trae", "trae-cn": "Trae CN",
            }
            display_name = _FRIENDLY_NAMES.get(app_name, app_name.capitalize())

            # 避免重复：窗口标题里若已包含应用名，就不再前缀
            title_lower = title.lower()
            if app_name.lower() in title_lower or display_name.lower() in title_lower:
                parts.append(f"老大正在使用 {title}")
            else:
                parts.append(f"老大正在使用 {display_name} — {title}")
        else:
            parts.append(f"老大正在使用 {title}")
    elif snap.active_app and snap.active_app != "other":
        # 回退：原始数据缺失时用分类标签
        app_label = APP_LABELS.get(snap.active_app, "在用电脑")
        parts.append(f"老大{app_label}")
    else:
        parts.append("老大正在用电脑")

    # ── 打字强度补充 ──
    text_label = TEXT_ACTIVITY_LABELS.get(snap.text_activity, "")
    if text_label and snap.text_activity not in ("idle", "browsing"):
        # 如果窗口描述中已经含有了类似的含义就不重复
        if text_label != "在聊天" and text_label != "在浏览":
            parts.append(text_label)

    # ── 活跃时长 ──
    if snap.active_duration_min > 5:
        mins = int(snap.active_duration_min)
        hours = mins // 60
        if hours > 0:
            parts.append(f"已连续工作 {hours} 小时 {mins % 60} 分钟")
        else:
            parts.append(f"已连续活跃 {mins} 分钟")

    return "，".join(parts) if parts else "老大似乎没在做什么"


# ══════════════════════════════════════════════════════════════════════
#  活动事件缓冲（供 LLM 定期总结使用）
# ══════════════════════════════════════════════════════════════════════

@dataclass
class ActivityEvent:
    ts: float
    event_type: str   # "typing", "app", "idle", "text", "clicking"
    detail: str       # 简短描述
    text_snippet: str = ""  # 打字片段（仅 typing 事件使用）


class ActivityBuffer:
    """收集活动事件，定期刷新给 LLM 总结。

    使用方法：
      buf.add("typing", "正常速度打字")
      buf.add("app", "切换到Chrome浏览")
      buf.feed_text(key)  # 每次按键时调用，累积打字内容
      ...
      events_text = buf.flush()  # → 事件列表文本（含打字片段），同时清空缓冲区
    """

    _DEDUP_INTERVAL = 180.0  # 同类型事件至少间隔 3 分钟才再次记录
    _TEXT_MAX = 400           # 滚动缓冲区最大字符数
    _SAMPLE_MAX = 300         # flush 输出时截断到 300 字符

    def __init__(self):
        self._events: list[ActivityEvent] = deque()
        self._text_acc: deque[str] = deque()  # 滚动文本累积器
        self._last_typing: str = ""
        self._last_typing_ts: float = 0.0
        self._last_app: str = ""
        self._last_app_ts: float = 0.0
        self._last_text: str = ""
        self._last_text_ts: float = 0.0
        self._last_clicking: str = ""
        self._last_clicking_ts: float = 0.0
        self._idle_start: float = 0.0
        self._active_duration: float = 0.0  # 本次缓冲段的累积活跃时长

    def add(self, event_type: str, detail: str):
        """添加一个活动事件。连续相同事件去重，但超过间隔后允许再次记录。"""
        now = time.time()

        # 去重：同类同内容在间隔时间内不重复添加
        if event_type == "typing" and detail == self._last_typing:
            if now - self._last_typing_ts < self._DEDUP_INTERVAL:
                return
        elif event_type == "app" and detail == self._last_app:
            if now - self._last_app_ts < self._DEDUP_INTERVAL:
                return
        elif event_type == "text" and detail == self._last_text:
            if now - self._last_text_ts < self._DEDUP_INTERVAL:
                return
        elif event_type == "clicking" and detail == self._last_clicking:
            if now - self._last_clicking_ts < self._DEDUP_INTERVAL:
                return

        if event_type == "typing":
            self._last_typing = detail
            self._last_typing_ts = now
        elif event_type == "app":
            self._last_app = detail
            self._last_app_ts = now
        elif event_type == "text":
            self._last_text = detail
            self._last_text_ts = now
        elif event_type == "clicking":
            self._last_clicking = detail
            self._last_clicking_ts = now

        # 如果是 typing 事件，记录当前的打字片段
        text_snippet = ""
        if event_type == "typing":
            text_snippet = self._text_sample()

        self._events.append(ActivityEvent(ts=now, event_type=event_type, detail=detail, text_snippet=text_snippet))

    def add_idle(self, duration_minutes: int):
        """记录一次空闲段。"""
        now = time.time()
        # 只记录 >= 1 分钟的空闲
        if duration_minutes >= 1:
            self._events.append(ActivityEvent(
                ts=now,
                event_type="idle",
                detail=f"空闲了约{duration_minutes}分钟"
            ))

    def feed_text(self, key_name: str):
        """喂入一个按键，累积打字内容到滚动缓冲区。

        仅处理可打印字符和少量控制字符（空格/回车/退格/Tab），
        功能键和组合键忽略。
        """
        if len(key_name) == 1:
            # 普通可打印字符（字母、数字、符号、中文等）
            self._text_acc.append(key_name)
        elif key_name == "Key.space":
            self._text_acc.append(" ")
        elif key_name in ("Key.enter", "\r", "\n"):
            self._text_acc.append("\n")
        elif key_name == "Key.backspace":
            if self._text_acc:
                self._text_acc.pop()
        elif key_name == "Key.tab":
            self._text_acc.append("\t")
        # 其余功能键一律忽略

        # 保持缓冲区大小在限制内
        while len(self._text_acc) > self._TEXT_MAX:
            self._text_acc.popleft()

    def _text_sample(self) -> str:
        """从累积器中取出格式化的文本片段。返回空字符串表示无内容。"""
        if not self._text_acc:
            return ""

        raw = "".join(self._text_acc)

        # 压缩连续空行（多个连续换行 → 最多保留一个空行）
        import re
        cleaned = re.sub(r'\n{3,}', '\n\n', raw)

        # 去除首尾空白
        cleaned = cleaned.strip()

        if not cleaned:
            return ""

        # 截断
        if len(cleaned) > self._SAMPLE_MAX:
            cleaned = cleaned[:self._SAMPLE_MAX - 3] + "..."

        return cleaned

    def flush(self) -> str:
        """取出所有缓冲事件，格式化为文本，清空缓冲区。

        连续相同事件会被压缩为 "事件 xN" 格式，减少上下文长度。
        打字片段紧跟在对应的打字事件后面显示。

        Returns:
            适合发给 LLM 总结的事件文本。
            格式：
            - 14:05 开始用VS Code写代码
            - 14:12 切换到Chrome浏览
            - 14:15 正常速度打字
              打字内容: def login_user...
            - 14:28 空闲了约3分钟
        """
        lines = []
        if self._events:
            i = 0
            while i < len(self._events):
                e = self._events[i]
                # 统计连续相同事件的个数（按 event_type + detail 判断）
                count = 1
                while i + count < len(self._events):
                    nxt = self._events[i + count]
                    if nxt.event_type == e.event_type and nxt.detail == e.detail:
                        count += 1
                    else:
                        break

                time_str = _ts_to_time(e.ts)
                detail = _event_to_nl(e.event_type, e.detail)
                if count > 1:
                    lines.append(f"- {time_str} {detail} x{count}")
                else:
                    lines.append(f"- {time_str} {detail}")
                
                # 如果是打字事件且有打字片段，紧跟在事件后面显示
                if e.event_type == "typing" and e.text_snippet:
                    lines.append(f"  打字内容: {e.text_snippet}")
                
                i += count

        # 清空所有状态
        self._events.clear()
        self._text_acc.clear()
        self._last_typing = ""
        self._last_typing_ts = 0.0
        self._last_app = ""
        self._last_app_ts = 0.0
        self._last_text = ""
        self._last_text_ts = 0.0
        self._last_clicking = ""
        self._last_clicking_ts = 0.0
        self._idle_start = 0.0

        if not lines:
            return ""

        return "\n".join(lines)

    @property
    def event_count(self) -> int:
        return len(self._events)

    @property
    def first_event_ts(self) -> float:
        if self._events:
            return self._events[0].ts
        return 0.0


def _ts_to_time(ts: float) -> str:
    from datetime import datetime
    return datetime.fromtimestamp(ts).strftime("%H:%M")


def _event_to_nl(event_type: str, detail: str) -> str:
    """将事件类型+细节转为简短中文描述。"""
    type_map = {
        "typing":    detail,              # "正常速度打字"
        "app":       f"切换到{detail}",    # "切换到Chrome浏览"
        "idle":      detail,              # "空闲了约3分钟"
        "text":      detail,              # "在写代码"
        "clicking":  "点击鼠标",
    }
    return type_map.get(event_type, detail)
