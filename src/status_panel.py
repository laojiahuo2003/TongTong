"""
个人中心面板 — 多 Tab（状态 | 统计 | 背包 | 商店 | 聊天 | 设置）
"""
import os, sys, re, html as _html_mod
from PyQt5.QtCore import Qt, pyqtSignal, QRectF, QPoint, QTimer, QEvent
from PyQt5.QtGui import (QFont, QColor, QPainter, QLinearGradient, QBrush,
                          QPainterPath, QPen, QPixmap, QImage)
from PyQt5.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QFrame,
    QInputDialog, QFileDialog, QSizePolicy, QApplication,
    QGridLayout, QLineEdit, QScrollArea, QMessageBox,
    QCheckBox, QComboBox,
)
from src.knowledge_hub import _MultiLineInput

# URL 正则（与 chat_service 保持一致）
_URL_RE  = re.compile(r"https?://\S+", re.IGNORECASE)
_TRAIL   = '.,;:!?\'"），。！？；：、'


def _text_to_html(text):
    """纯文本 → HTML：URL 转可点击链接，换行转 <br>"""
    parts = _URL_RE.split(text)
    urls  = _URL_RE.findall(text)
    out   = []
    for i, part in enumerate(parts):
        out.append(_html_mod.escape(part).replace("\n", "<br>"))
        if i < len(urls):
            u = urls[i].rstrip(_TRAIL)
            short = u if len(u) <= 46 else u[:43] + "…"
            out.append(
                f'<a href="{u}" style="color:#4a7cc7;text-decoration:underline;">'
                f'{_html_mod.escape(short)}</a>'
            )
    return "".join(out)

BG = "#fdf6f0"; CARD = "#fff8f3"; CARD2 = "#f5ede4"
BD = "#e8d8cc"; BD2 = "#d4c4b8"
T1 = "#5a4035"; T2 = "#8a7060"; T3 = "#c4a898"
TB = "#c4784a"; BGB = "#f0e8e0"; ACC = "#b09480"
CH = ("#f0b060","#f8d090"); CHP = ("#f0c850","#f8e080")
CE = ("#70c8c8","#a0e8e8"); CI = ("#f080a8","#f8b0c8"); CX = ("#c4a8d8","#a088c8")
MC = {"happy":"#7cc8a0","normal":"#5ba8d4","sad":"#7070c0",
      "hungry":"#e0a060","sleepy":"#c488d8","sleeping":"#c488d8"}
from src.user_data import avatar_path as _avatar_path
AVATAR_SAVE = _avatar_path()
ATTR_W = 96

_TASK_ICON = {
    "feed": "🍔", "pet": "✋", "play": "🏸", "cat": "🐱",
    "online": "⏱", "study": "📖", "chat": "💬", "sleep": "💤",
    "login": "📅",
}

def _asset(n):
    """定位打包时捆绑的只读资源（icons/ 等）"""
    b = sys._MEIPASS if getattr(sys,"frozen",False) else os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(b, n)

# ── DPI 等比缩放工具 ─────────────────────────────────────────
_ui_scale = 1.0  # StatusPanel / MemoryWindow __init__ 中设置

def _s(px):
    """缩放像素值 — 面板内部布局尺寸"""
    return max(1, round(px * _ui_scale))

def _fs(pt):
    """缩放字号 — 保证最小可读性"""
    return max(7, round(pt * _ui_scale))

# ── 工具控件 ────────────────────────────────────────────────
class AvatarWidget(QWidget):
    clicked = pyqtSignal()
    def __init__(self, sz=64, parent=None):
        super().__init__(parent); self._sz=sz; self.setFixedSize(sz+6,sz+6)
        self._px=None; self._mc=QColor(MC["normal"]); self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("点击更换头像"); self._load()
    def _load(self):
        _dpr = QApplication.primaryScreen().devicePixelRatio()
        for p in [_asset(AVATAR_SAVE), _asset(os.path.join("icons","avatar_default.png")), _asset(os.path.join("icons","icon.png"))]:
            if os.path.exists(p):
                px=QPixmap(p)
                if not px.isNull():
                    ds = int(self._sz * _dpr)
                    self._px=px.scaled(ds,ds,Qt.KeepAspectRatio,Qt.SmoothTransformation)
                    self._px.setDevicePixelRatio(_dpr)
                    return
    def load_custom(self,path):
        _dpr = QApplication.primaryScreen().devicePixelRatio()
        px=QPixmap(path)
        if not px.isNull():
            ds = int(self._sz * _dpr)
            self._px=px.scaled(ds,ds,Qt.KeepAspectRatio,Qt.SmoothTransformation)
            self._px.setDevicePixelRatio(_dpr)
            self._px.save(_asset(AVATAR_SAVE),"PNG"); self.update()
    def set_mood(self,k): self._mc=QColor(MC.get(k,"#5ba8d4")); self.update()
    def paintEvent(self,_):
        p=QPainter(self); p.setRenderHint(QPainter.Antialiasing); p.setRenderHint(QPainter.SmoothPixmapTransform)
        s=self._sz; o=3
        # 绘制彩色圆圈边框
        p.setPen(QPen(self._mc,3)); p.setBrush(Qt.NoBrush)
        p.drawEllipse(o//2, o//2, s+o, s+o)
        # 裁剪到圆形区域
        cl=QPainterPath(); cl.addEllipse(QRectF(o,o,s,s)); p.setClipPath(cl)
        if self._px:
            # DPR pixmap 逻辑尺寸 = s，drawPixmap 自动按逻辑大小绘制
            p.drawPixmap(o, o, self._px)
        p.end()
    def mousePressEvent(self,e):
        if e.button()==Qt.LeftButton: self.clicked.emit()

class GradBar(QWidget):
    def __init__(self,cs,ce,parent=None):
        super().__init__(parent); self._v=80; self._cs=cs; self._ce=ce
        self.setFixedHeight(_s(10)); self.setSizePolicy(QSizePolicy.Expanding,QSizePolicy.Fixed)
    def set_value(self,v): self._v=max(0,min(100,v)); self.update()
    def paintEvent(self,_):
        p=QPainter(self); p.setRenderHint(QPainter.Antialiasing)
        w,h,r=self.width(),self.height(),self.height()/2
        p.setPen(Qt.NoPen); p.setBrush(QColor(CARD2)); p.drawRoundedRect(0,0,w,h,r,r)
        fw=max(int(w*self._v/100),h)
        g=QLinearGradient(0,0,fw,0); g.setColorAt(0,QColor(self._cs)); g.setColorAt(1,QColor(self._ce))
        p.setBrush(QBrush(g)); p.drawRoundedRect(0,0,fw,h,r,r); p.end()

def _div():
    f=QFrame(); f.setFixedHeight(1); f.setStyleSheet(f"background:{BD};border:none;"); return f

def _lbl(t="",sz=12,c=T1,bold=False):
    lb=QLabel(t); f=QFont("Microsoft YaHei",_fs(sz)); f.setBold(bold); lb.setFont(f)
    lb.setStyleSheet(f"color:{c};background:transparent;border:none;padding:0;margin:0;"); return lb

def _ibtn(icon,label):
    b=QPushButton(f"{icon}\n{label}"); b.setFixedHeight(_s(60)); b.setFont(QFont("Microsoft YaHei", _fs(9)))
    b.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
    b.setStyleSheet(f"QPushButton{{background:{CARD};color:{T2};border:1.5px solid {BD};border-radius:{_s(10)}px;padding:{_s(4)}px 0;}}"
                    f"QPushButton:hover{{background:{BGB};border-color:{BD2};color:{T1};}}"
                    f"QPushButton:pressed{{background:{CARD2};}}")
    return b

def _clear_layout(layout):
    """递归清除 layout 内所有 widget 和子 layout"""
    if layout is None:
        return
    while layout.count():
        it = layout.takeAt(0)
        w = it.widget()
        if w:
            w.setParent(None)
            w.deleteLater()
        sub = it.layout()
        if sub:
            _clear_layout(sub)


# ══════════════════════════════════════════════════════════════
#  可折叠区域 — 用于设置页分组
# ══════════════════════════════════════════════════════════════
class CollapsibleSection(QWidget):
    """可点击标题栏 + 可折叠内容区域。"""

    def __init__(self, title: str, parent=None, expanded: bool = False):
        super().__init__(parent)
        self._expanded = expanded
        self.setStyleSheet("background:transparent;border:none;")

        # 外层垂直布局
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # 标题栏（可点击）
        self._header = QPushButton()
        self._header.setCursor(Qt.PointingHandCursor)
        self._header.setFixedHeight(_s(38))
        self._header.clicked.connect(self._toggle)
        outer.addWidget(self._header)

        # 标题栏内部布局
        hr = QHBoxLayout(self._header)
        hr.setContentsMargins(_s(6), _s(4), _s(4), _s(4))
        hr.setSpacing(_s(6))
        self._title_label = QLabel(title)
        self._title_label.setFont(QFont("Microsoft YaHei", _fs(12), QFont.Bold))
        self._title_label.setStyleSheet(f"color:{T1};background:transparent;border:none;")
        hr.addWidget(self._title_label)
        hr.addStretch()
        self._arrow = QLabel("▼" if expanded else "▶")
        self._arrow.setFont(QFont("Microsoft YaHei", _fs(10)))
        self._arrow.setStyleSheet(f"color:{T2};background:transparent;border:none;")
        self._arrow.setFixedWidth(_s(18))
        self._arrow.setAlignment(Qt.AlignCenter)
        hr.addWidget(self._arrow)
        self._style_header()

        # 分割线
        self._div = QFrame()
        self._div.setFixedHeight(1)
        self._div.setStyleSheet(f"background:{BD};border:none;")
        outer.addWidget(self._div)

        # 内容容器
        self._content = QWidget()
        self._content.setStyleSheet("background:transparent;border:none;")
        self._content.setVisible(expanded)
        self.content_layout = QVBoxLayout(self._content)
        self.content_layout.setContentsMargins(_s(8), _s(4), _s(8), _s(4))
        self.content_layout.setSpacing(_s(2))
        outer.addWidget(self._content)

    def _toggle(self):
        self._expanded = not self._expanded
        self._arrow.setText("▼" if self._expanded else "▶")
        self._content.setVisible(self._expanded)
        self._style_header()

    def _style_header(self):
        bg = BGB if self._expanded else CARD
        self._header.setStyleSheet(
            f"QPushButton{{background:{bg};border:1.5px solid {BD};"
            f"border-radius:{_s(10)}px;}}"
            f"QPushButton:hover{{background:#e8ddd3;}}"
        )

    @property
    def expanded(self) -> bool:
        return self._expanded

    @expanded.setter
    def expanded(self, value: bool):
        if self._expanded != value:
            self._toggle()

    def addWidget(self, w):
        self.content_layout.addWidget(w)

    def addLayout(self, layout):
        self.content_layout.addLayout(layout)

    def addSpacing(self, px):
        self.content_layout.addSpacing(px)

    def addStretch(self, n=0):
        self.content_layout.addStretch(n)


# ══════════════════════════════════════════════════════════════
#  独立记忆管理窗口
# ══════════════════════════════════════════════════════════════
class MemoryWindow(QWidget):
    _BASE_MW, _BASE_MH = 500, 700
    _DESIGN_H = 1440   # 设计基准：2560×1440 @ 100% DPI

    def __init__(self, chat_service, parent=None):
        super().__init__(parent)
        self._cs = chat_service
        self.setWindowFlags(Qt.WindowStaysOnTopHint | Qt.Tool | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        from PyQt5.QtWidgets import QApplication
        scr = QApplication.primaryScreen()
        logical_h = scr.geometry().height() if scr else 1440
        avail_h = scr.availableGeometry().height() if scr else 1080
        _scale = min(1.0, logical_h / self._DESIGN_H)
        global _ui_scale; _ui_scale = _scale
        self.MW = max(260, int(self._BASE_MW * _scale))
        self.MH = max(360, int(self._BASE_MH * _scale))
        self.MH = min(self.MH, avail_h - 60)
        self.setFixedSize(self.MW, self.MH)
        self._dp = QPoint(); self._dg = False
        # 居中显示
        scr_geo = scr.geometry() if scr else QApplication.desktop().screenGeometry()
        self.move((scr_geo.width() - self.MW) // 2, (scr_geo.height() - self.MH) // 2)
        self._build()

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton: self._dg = True; self._dp = e.globalPos() - self.frameGeometry().topLeft()
    def mouseMoveEvent(self, e):
        if self._dg and e.buttons() == Qt.LeftButton: self.move(e.globalPos() - self._dp)
    def mouseReleaseEvent(self, _): self._dg = False

    def _build(self):
        root = QWidget(self); root.setGeometry(0, 0, self.MW, self.MH); root.setObjectName("MR")
        root.setStyleSheet(f"QWidget#MR{{background:{BG};border-radius:{_s(20)}px;border:1.5px solid {BD};}}")
        ml = QVBoxLayout(root); ml.setContentsMargins(_s(16), _s(14), _s(16), _s(12)); ml.setSpacing(0)

        # 标题栏
        h = QHBoxLayout()
        h.addWidget(_lbl("📝 记忆管理", 13, T1, True)); h.addStretch()
        mi = self._cs.get_memory_info()
        self._stat_lbl = _lbl(f"{mi['facts_count']} 条记忆", 10, T3)
        h.addWidget(self._stat_lbl); h.addSpacing(_s(8))
        cb = QPushButton("✕"); cb.setFixedSize(_s(28), _s(28))
        cb.setStyleSheet(f"QPushButton{{background:transparent;color:{T3};border:none;font-size:{_s(14)}px;border-radius:{_s(14)}px;}}"
                         f"QPushButton:hover{{background:{CARD2};color:{T2};}}")
        cb.clicked.connect(self.close); h.addWidget(cb)
        ml.addLayout(h); ml.addSpacing(_s(10))

        # 记忆列表（可滚动）
        self._mem_widget = QWidget()
        self._mem_widget.setStyleSheet("background:transparent;border:none;")
        self._mem_layout = QVBoxLayout(self._mem_widget)
        self._mem_layout.setContentsMargins(_s(4), _s(4), _s(4), _s(4))
        self._mem_layout.setSpacing(_s(4))

        sa = QScrollArea(); sa.setWidgetResizable(True)
        sa.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        sa.setStyleSheet(
            f"QScrollArea{{border:1px solid {BD};border-radius:{_s(12)}px;background:{CARD};}}"
            f"QScrollBar:vertical{{width:{_s(5)}px;background:{CARD2};}}"
            f"QScrollBar::handle:vertical{{background:{BD};border-radius:{_s(2)}px;}}"
            f"QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical{{height:0px;}}")
        sa.setWidget(self._mem_widget)
        ml.addWidget(sa, 1)

        self._rebuild()

        # 添加记忆
        ml.addSpacing(_s(10))
        ml.addWidget(_lbl("手动添加记忆", 10, T2)); ml.addSpacing(_s(4))
        ar = QHBoxLayout(); ar.setSpacing(_s(6))
        self._inp = _MultiLineInput("输入想让它记住的内容…")
        self._inp.submitted.connect(self._add)
        ar.addWidget(self._inp, 1)
        ab = QPushButton("添加"); ab.setFixedSize(_s(56), _s(36))
        ab.setFont(QFont("Microsoft YaHei", _fs(10), QFont.Bold))
        ab.setStyleSheet(
            f"QPushButton{{background:#e8d0c0;color:{T1};border:none;border-radius:{_s(10)}px;}}"
            f"QPushButton:hover{{background:#dcc0b0;}}")
        ab.clicked.connect(self._add); ar.addWidget(ab)
        ml.addLayout(ar)

        # 清空按钮
        ml.addSpacing(_s(10))
        clr = QPushButton("清除所有记忆"); clr.setFixedHeight(_s(36))
        clr.setFont(QFont("Microsoft YaHei", _fs(10)))
        clr.setStyleSheet(
            f"QPushButton{{background:#fbe9e7;color:#c62828;border:1px solid #ef9a9a;"
            f"border-radius:{_s(10)}px;padding:0 {_s(16)}px;}}"
            f"QPushButton:hover{{background:#ffcdd2;}}")
        clr.clicked.connect(self._clear_all)
        cr = QHBoxLayout(); cr.addWidget(clr); cr.addStretch()
        ml.addLayout(cr)

    def _rebuild(self):
        while self._mem_layout.count():
            it = self._mem_layout.takeAt(0)
            if it.widget(): it.widget().deleteLater()

        facts = self._cs.get_facts()
        mi = self._cs.get_memory_info()
        self._stat_lbl.setText(f"{mi['facts_count']} 条记忆")

        if not facts:
            empty = _lbl("暂无记忆，说说你的喜好让我记住吧~", 10, T3)
            empty.setAlignment(Qt.AlignCenter); empty.setWordWrap(True)
            self._mem_layout.addWidget(empty)
        else:
            for idx, fact in enumerate(reversed(facts)):
                real_idx = len(facts) - 1 - idx
                row = QHBoxLayout(); row.setContentsMargins(_s(10), _s(4), _s(8), _s(4)); row.setSpacing(_s(8))
                txt = QLabel(fact)
                txt.setFont(QFont("Microsoft YaHei", _fs(10)))
                txt.setWordWrap(True)
                txt.setStyleSheet(f"color:{T1};background:transparent;border:none;padding:0;")
                del_btn = QPushButton("×"); del_btn.setFixedSize(_s(24), _s(24))
                del_btn.setFont(QFont("Arial", _fs(12), QFont.Bold))
                del_btn.setStyleSheet(
                    f"QPushButton{{background:transparent;color:{T3};border:none;"
                    f"border-radius:{_s(12)}px;}}"
                    f"QPushButton:hover{{background:#fde8e8;color:#c62828;}}")
                del_btn.clicked.connect(lambda _, i=real_idx: self._del(i))
                row.addWidget(txt, 1); row.addWidget(del_btn, 0, Qt.AlignTop)
                w = QWidget()
                w.setStyleSheet(f"background:{CARD};border-radius:{_s(10)}px;border:none;")
                w.setLayout(row)
                self._mem_layout.addWidget(w)
        self._mem_layout.addStretch()

    def _add(self):
        text = self._inp.toPlainText().strip()
        if not text: return
        self._cs.manual_add_fact(text)
        self._inp.clear()
        self._rebuild()

    def _del(self, index):
        self._cs.manual_remove_fact(index)
        self._rebuild()

    def _clear_all(self):
        ret = QMessageBox.question(
            self, "清除记忆",
            "确定要清除桌宠的所有记忆吗？\n这将删除所有对话历史和关于老大的记忆。",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if ret == QMessageBox.Yes:
            self._cs.clear_memory()
            self._rebuild()

    def paintEvent(self, _): pass


# ══════════════════════════════════════════════════════════════
class StatusPanel(QWidget):
    feed_clicked=pyqtSignal(); sleep_clicked=pyqtSignal(); wake_clicked=pyqtSignal()
    pet_clicked=pyqtSignal(); game_clicked=pyqtSignal()
    cat_clicked=pyqtSignal(); study_clicked=pyqtSignal()
    rename_requested=pyqtSignal(str)
    _chat_reply_signal=pyqtSignal(str, str)  # reply, error
    _test_result_signal=pyqtSignal(str)    # status text
    _action_reply_signal=pyqtSignal(str, str)  # reply, error (动作触发的 AI 回复)
    action_bubble=pyqtSignal(str)               # 动作回复文本，发给桌宠气泡展示
    rest_config_changed=pyqtSignal(dict)         # 休息提醒配置变更，发给 PetWindow
    brain_config_changed=pyqtSignal(dict)        # 大脑配置变更，发给 PetWindow
    pinner_config_changed=pyqtSignal(dict)        # 窗口置顶配置变更，发给 PetWindow
    _BASE_PW = 430
    _BASE_PH = 820
    _DESIGN_H = 1440   # 设计基准：2560×1440 @ 100% DPI

    # ── 聊天内容 → 期待动作 关键词映射 ──
    # NOTE: 所有关键词至少 2 字，避免单字子串误触发导致 pending_action 被错误设置。
    _ACTION_KEYWORDS: dict[str, list[str]] = {
        "feed":  ["好饿", "肚子饿", "饿了", "吃饭", "吃东西", "喂食", "喂我", "投喂",
                  "零食", "蛋糕", "点心", "汉堡", "苹果", "糖果", "美食", "大餐"],
        "pet":   ["摸摸", "摸头", "抱抱", "蹭蹭", "亲亲", "抚摸", "撸一撸"],
        "cat":   ["猫咪", "猫猫", "小猫", "变猫", "学猫", "喵喵", "猫叫"],
        "play":  ["打球", "羽毛球", "玩游戏", "玩耍", "运动", "陪我玩", "打一局"],
        "sleep": ["困了", "好困", "睡觉", "休息", "打盹", "瞌睡", "眯一会", "好累", "累了"],
        "study": ["学习", "看书", "读书", "复习", "写作业", "做作业", "功课"],
    }
    # 动作 → 注入给 AI 的上下文描述
    _ACTION_NOTIFY: dict[str, str] = {
        "feed":  "[用户刚刚喂了你食物]",
        "pet":   "[用户刚刚摸了摸你的头]",
        "play":  "[用户刚刚陪你玩了一局羽毛球]",
        "sleep": "[用户帮你盖好了被子，让你去睡觉]",
        "cat":   "[用户刚刚带你一起和猫猫们玩耍了]",
        "study": "[用户刚刚让你去学习了]",
    }

    def __init__(self, game_systems=None, chat_service=None, parent=None):
        super().__init__(parent)
        self.setWindowFlags(Qt.WindowStaysOnTopHint|Qt.Tool|Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        # ── 根据屏幕逻辑高度等比缩放面板尺寸 ──
        # AA_EnableHighDpiScaling 已按 DPR 放大渲染，
        # 此处只需用逻辑高度适配不同物理屏幕
        screen = QApplication.primaryScreen()
        logical_h = screen.geometry().height() if screen else 1440
        avail_h = screen.availableGeometry().height() if screen else 1080
        _scale = min(1.0, logical_h / self._DESIGN_H)
        global _ui_scale; _ui_scale = _scale
        self.PW = max(280, int(self._BASE_PW * _scale))
        self.PH = max(450, int(self._BASE_PH * _scale))
        self.PH = min(self.PH, avail_h - 60)
        self.setFixedSize(self.PW, self.PH)
        self._dp=QPoint(); self._dg=False
        self._gs=game_systems; self._cs=chat_service; self._ps=None; self._is=None
        # 首次使用时自动打开设置页引导用户填 API Key
        self._tab = "settings" if (chat_service and chat_service.is_first_launch) else "status"
        self._chat_reply_signal.connect(self._on_chat_reply)
        self._test_result_signal.connect(self._on_test_result)
        self._action_reply_signal.connect(self._on_action_reply)
        self._pending_typing_lbl=None
        self._pending_action: str | None = None   # 期待的动作类型
        self._pending_action_ts: float = 0.0      # 记录时间戳
        self._build()

    def mousePressEvent(self,e):
        if e.button()==Qt.LeftButton: self._dg=True; self._dp=e.globalPos()-self.frameGeometry().topLeft()
    def mouseMoveEvent(self,e):
        if self._dg and e.buttons()==Qt.LeftButton: self.move(e.globalPos()-self._dp)
    def mouseReleaseEvent(self,_): self._dg=False

    def _build(self):
        root=QWidget(self); root.setGeometry(0,0,self.PW,self.PH); root.setObjectName("R")
        root.setStyleSheet(f"QWidget#R{{background:{BG};border-radius:{_s(20)}px;border:1.5px solid {BD};}}")
        ml=QVBoxLayout(root); ml.setContentsMargins(_s(16), _s(14), _s(16), _s(12)); ml.setSpacing(0)

        # 标题
        h=QHBoxLayout(); h.addWidget(_lbl("个人中心",12,T3))
        h.addStretch()
        self._coin=_lbl("💰 0",12,TB,True); h.addWidget(self._coin); h.addSpacing(_s(8))
        cb=QPushButton("✕"); cb.setFixedSize(_s(28), _s(28))
        cb.setStyleSheet(f"QPushButton{{background:transparent;color:{T3};border:none;font-size:{_s(14)}px;border-radius:{_s(14)}px;}}"
                         f"QPushButton:hover{{background:{CARD2};color:{T2};}}")
        cb.clicked.connect(self.hide); h.addWidget(cb)
        ml.addLayout(h); ml.addSpacing(_s(8))

        # Tab 栏
        tr=QHBoxLayout(); tr.setSpacing(_s(2))
        self._tbs={}
        for tid,nm in [("status","状态"),("stats","统计"),("chat","聊天"),("settings","设置")]:
            tb=QPushButton(nm); tb.setFixedHeight(_s(30)); tb.setFont(QFont("Microsoft YaHei", _fs(10)))
            tb.setCursor(Qt.PointingHandCursor)
            tb.clicked.connect(lambda _=None,t=tid: self._go(t))
            tr.addWidget(tb); self._tbs[tid]=tb
        ml.addLayout(tr); ml.addSpacing(_s(8))
        self._style_tabs()

        # 内容区容器
        self._container=QWidget()
        self._container.setStyleSheet("background:transparent;border:none;")
        self._cl=QVBoxLayout(self._container)
        self._cl.setContentsMargins(_s(0), _s(0), _s(0), _s(0)); self._cl.setSpacing(_s(6))
        ml.addWidget(self._container,1)
        # 根据 _tab 初始页
        {"status":self._pg_status,"settings":self._pg_settings}.get(self._tab, self._pg_status)()

    def _style_tabs(self):
        for tid,tb in self._tbs.items():
            if tid==self._tab:
                tb.setStyleSheet(f"QPushButton{{background:#e8d0c0;color:{T1};border:none;border-radius:{_s(8)}px;font-weight:bold;padding:{_s(2)}px {_s(6)}px;}}")
            else:
                tb.setStyleSheet(f"QPushButton{{background:transparent;color:{T2};border:none;border-radius:{_s(8)}px;padding:{_s(2)}px {_s(6)}px;}}"
                                 f"QPushButton:hover{{background:#f0e4d8;}}")

    def _go(self,t):
        self._tab=t; self._style_tabs(); self._clear()
        {"status":self._pg_status,"stats":self._pg_stats,
         "chat":self._pg_chat,"settings":self._pg_settings}[t]()

    def _clear(self):
        _clear_layout(self._cl)

    # ════════════════════  状态页  ════════════════════════════
    def _pg_status(self):
        L=self._cl

        scroll_area = QScrollArea()
        scroll_area.setWidgetResizable(True)
        scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll_area.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll_area.setStyleSheet(f"QScrollArea{{border:none;background:transparent;}}")
        scroll_content = QWidget()
        scroll_content.setStyleSheet("background:transparent;border:none;")
        S = QVBoxLayout(scroll_content)
        S.setContentsMargins(_s(0), _s(0), _s(4), _s(0))
        S.setSpacing(0)

        # 头像行
        hr=QHBoxLayout(); hr.setSpacing(_s(14))
        self._avatar=AvatarWidget(_s(64)); self._avatar.clicked.connect(self._pick_av)
        # NOTE: AlignVCenter 让头像在头像行内垂直居中，避免贴顶显示
        hr.addWidget(self._avatar,0,Qt.AlignVCenter)
        ic=QVBoxLayout(); ic.setSpacing(_s(4))
        nr=QHBoxLayout(); nr.setSpacing(_s(4))
        self.name_label=_lbl("嗵",15,T1,True)
        self.name_label.setSizePolicy(QSizePolicy.Preferred,QSizePolicy.Preferred)
        rb=QPushButton("✏"); rb.setFixedSize(_s(20), _s(20))
        rb.setStyleSheet(f"QPushButton{{background:transparent;color:{T3};border:none;font-size:{_s(11)}px;}}"
                         f"QPushButton:hover{{color:{ACC};}}")
        rb.clicked.connect(self._rename); nr.addWidget(self.name_label); nr.addWidget(rb); nr.addStretch()
        ic.addLayout(nr)
        self.mood_label=_lbl("😊 开心",11,T2); ic.addWidget(self.mood_label)
        self._lv=_lbl("⭐ Lv.1",10,TB)
        self._lv.setStyleSheet(f"color:{TB};background:{BGB};border:none;border-radius:{_s(8)}px;padding:{_s(2)}px {_s(8)}px;")
        lc=QHBoxLayout(); lc.addWidget(self._lv); lc.addStretch(); ic.addLayout(lc)
        hr.addLayout(ic)
        S.addLayout(hr); S.addSpacing(_s(4))

        # 心情色环图例
        ring_row = QHBoxLayout(); ring_row.setSpacing(_s(4))
        ring_row.setContentsMargins(_s(0), _s(0), _s(0), _s(0))
        for color, mood_name in [
            ("#7cc8a0", "开心"), ("#5ba8d4", "普通"), ("#7070c0", "难过"),
            ("#e0a060", "饥饿"), ("#c488d8", "困倦"),
        ]:
            dot = QLabel("●")
            dot.setFont(QFont("Microsoft YaHei", _fs(7)))
            dot.setStyleSheet(f"color:{color};background:transparent;border:none;padding:0;margin:0;")
            ring_row.addWidget(dot)
            mood_lbl = QLabel(mood_name)
            mood_lbl.setFont(QFont("Microsoft YaHei", _fs(8)))
            mood_lbl.setStyleSheet(f"color:{T3};background:transparent;border:none;padding:0;margin:0;")
            ring_row.addWidget(mood_lbl)
        ring_row.addStretch()
        S.addLayout(ring_row); S.addSpacing(_s(8))

        # 经验
        er=QHBoxLayout(); er.addWidget(_lbl("经验值",10,T3)); er.addStretch()
        self._ev=_lbl("0/100",10,T3); er.addWidget(self._ev)
        S.addLayout(er); S.addSpacing(_s(3))
        self._eb=GradBar(*CX); S.addWidget(self._eb); S.addSpacing(_s(4))

        # 经验获取提示
        exp_tip = _lbl("💡 陪伴自动积累 · 📖学习+5 · ⭐经验星+20 · 📅签到奖励", 8, T3)
        exp_tip.setWordWrap(True)
        exp_tip.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        exp_tip.setStyleSheet(
            f"color:{T3};background:{CARD};border:1px dashed {BD};"
            f"border-radius:{_s(8)}px;padding:{_s(4)}px {_s(8)}px;margin:0;")
        S.addWidget(exp_tip); S.addSpacing(_s(10))
        S.addWidget(_div()); S.addSpacing(_s(8))

        # 签到
        sr=QHBoxLayout()
        self._sb=QPushButton("📅 签到"); self._sb.setFixedHeight(_s(34)); self._sb.setFont(QFont("Microsoft YaHei", _fs(11)))
        self._sb.setStyleSheet(f"QPushButton{{background:#e8f5e9;color:#388e3c;border:1.5px solid #a5d6a7;border-radius:{_s(10)}px;padding:0 {_s(16)}px;}}"
                               f"QPushButton:hover{{background:#c8e6c9;}}"
                               f"QPushButton:disabled{{background:{CARD2};color:{T3};border-color:{BD};}}")
        self._sb.clicked.connect(self._sign)
        self._si=_lbl("",10,T3); sr.addWidget(self._sb); sr.addSpacing(_s(8)); sr.addWidget(self._si,1)
        S.addLayout(sr); S.addSpacing(_s(8)); S.addWidget(_div()); S.addSpacing(_s(8))

        # 属性
        S.addWidget(_lbl("属性",11,T3)); S.addSpacing(_s(6))
        self._bars={}; self._vl={}
        for label_text,colors,key in [("精力",CE,"energy"),("心情",CHP,"happy"),("调皮",CH,"playful"),("灵感",CX,"inspire")]:
            row=QHBoxLayout(); row.setSpacing(_s(8)); row.setContentsMargins(_s(0), _s(2), _s(0), _s(2))
            nl=_lbl(label_text,11,T2)
            nl.setFixedWidth(_s(ATTR_W))
            nl.setAlignment(Qt.AlignLeft|Qt.AlignVCenter)
            bar=GradBar(*colors)
            vl=_lbl("80",10,T2); vl.setMinimumWidth(_s(32)); vl.setAlignment(Qt.AlignRight|Qt.AlignVCenter)
            self._bars[key]=bar; self._vl[key]=vl
            row.addWidget(nl); row.addWidget(bar,1); row.addWidget(vl)
            S.addLayout(row); S.addSpacing(_s(4))

        S.addSpacing(_s(6)); S.addWidget(_div()); S.addSpacing(_s(8))

        # ── 连续工作时间 ──
        row = QHBoxLayout(); row.setSpacing(_s(8)); row.setContentsMargins(_s(0), _s(2), _s(0), _s(2))
        nl = _lbl("连续工作", 11, T2)
        nl.setFixedWidth(_s(ATTR_W))
        nl.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self._work_dur_label = _lbl("—", 10, T2)
        self._work_dur_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        row.addWidget(nl); row.addStretch(); row.addWidget(self._work_dur_label)
        S.addLayout(row); S.addSpacing(_s(6))

        S.addSpacing(_s(6)); S.addWidget(_div()); S.addSpacing(_s(8))

        # 互动
        S.addWidget(_lbl("互动",11,T3)); S.addSpacing(_s(6))
        grid=QGridLayout(); grid.setSpacing(_s(6))
        btns=[("🍔","喂食",self.feed_clicked),("✋","摸摸",self.pet_clicked),
              ("🏸","羽毛球",self.game_clicked),("🐱","变猫猫",self.cat_clicked),
              ("📖","学习",self.study_clicked),("💤","睡觉",self.sleep_clicked),
              ("🌅","唤醒",self.wake_clicked)]
        for idx,(icon,label,sig) in enumerate(btns):
            b=_ibtn(icon,label); b.clicked.connect(sig.emit)
            grid.addWidget(b, idx//4, idx%4)
        S.addLayout(grid)

        # 底部信息
        S.addSpacing(_s(12)); S.addWidget(_div()); S.addSpacing(_s(6))
        self.info_label=_lbl("",10,T3); self.info_label.setAlignment(Qt.AlignCenter); self.info_label.setWordWrap(True)
        S.addWidget(self.info_label)
        S.addSpacing(_s(4))

        scroll_area.setWidget(scroll_content)
        L.addWidget(scroll_area, 1)

    # ════════════════════  任务页  ════════════════════════════
    def _pg_stats(self):
        L = self._cl
        L.addWidget(_lbl("📊 输入统计", 15, T1, True))
        L.addSpacing(_s(8))

        # 获取数据
        is_ = self._is
        ps = self._ps
        today_keys = is_.today_keystrokes if is_ else 0
        today_clicks = is_.today_mouse_clicks if is_ else 0
        total_keys = ps.total_keystrokes if ps else 0
        total_clicks = ps.total_mouse_clicks if ps else 0

        # ── 数字卡片行 ──
        cards_row = QHBoxLayout()
        cards_row.setSpacing(_s(8))
        for icon, label, today, total in [
            ("⌨️", "键盘敲击", today_keys, total_keys),
            ("🖱️", "鼠标点击", today_clicks, total_clicks),
        ]:
            card = QWidget()
            card.setStyleSheet(
                f"background:{CARD};border-radius:{_s(14)}px;border:1.5px solid {BD};")
            cl = QVBoxLayout(card)
            cl.setContentsMargins(_s(14), _s(12), _s(14), _s(12))
            cl.setSpacing(_s(4))

            # 图标 + 标题
            h = QHBoxLayout()
            h.addWidget(_lbl(f"{icon} {label}", 11, T1, True))
            h.addStretch()
            cl.addLayout(h)

            # 今日数值（大数字）
            today_row = QHBoxLayout()
            today_row.addWidget(_lbl("今日", 9, T3))
            today_row.addStretch()
            today_num = _lbl(f"{today:,}", 22, TB, True)
            cl.addWidget(today_num)

            # 总计
            total_row = QHBoxLayout()
            total_row.addWidget(_lbl("总计", 9, T3))
            total_row.addStretch()
            total_row.addWidget(_lbl(f"{total:,}", 11, T2, True))
            cl.addLayout(total_row)

            # 条形图：今日占总计的百分比
            pct = min(100, int(today / max(1, total) * 100)) if total > 0 else 0
            bar_bg = QWidget()
            bar_bg.setFixedHeight(_s(6))
            bar_bg.setStyleSheet(
                f"background:{BGB};border-radius:{_s(3)}px;border:none;")
            bar_fill = QWidget(bar_bg)
            bar_w = max(_s(4), int(card.width() * 0.7 * pct / 100))
            bar_fill.setFixedSize(bar_w, _s(6))
            bar_fill.setStyleSheet(
                f"background:{TB};border-radius:{_s(3)}px;border:none;")
            cl.addWidget(bar_bg)
            cl.addWidget(_lbl(f"今日占比 {pct}%", 8, T3))

            cards_row.addWidget(card, 1)
        L.addLayout(cards_row)

        L.addSpacing(_s(16))

        # ── 可视化图表区域 ──
        L.addWidget(_lbl("📈 趋势", 13, T1, True))
        L.addSpacing(_s(6))

        chart_card = QWidget()
        chart_card.setStyleSheet(
            f"background:{CARD};border-radius:{_s(14)}px;border:1.5px solid {BD};")
        chart_lay = QVBoxLayout(chart_card)
        chart_lay.setContentsMargins(_s(14), _s(12), _s(14), _s(12))
        chart_lay.setSpacing(_s(8))

        # 键盘 vs 鼠标对比条
        chart_lay.addWidget(_lbl("键盘 ⌨️  vs  鼠标 🖱️（总计）", 10, T1, True))
        max_val = max(1, total_keys, total_clicks)
        for icon, val, color in [
            ("⌨️", total_keys, "#c4784a"),
            ("🖱️", total_clicks, "#6a9fd8"),
        ]:
            row = QHBoxLayout()
            row.setSpacing(_s(8))
            row.addWidget(_lbl(icon, 10, T1))
            pct_bar = int(val / max_val * 100)
            bar_container = QWidget()
            bar_container.setFixedHeight(_s(18))
            bar_container.setStyleSheet(
                f"background:{BGB};border-radius:{_s(4)}px;border:none;")
            bar = QWidget(bar_container)
            bar.setFixedSize(max(_s(2), int(bar_container.width() * 0.6 * pct_bar / 100)),
                             _s(18))
            bar.setStyleSheet(
                f"background:{color};border-radius:{_s(4)}px;border:none;")
            row.addWidget(bar_container, 1)
            row.addWidget(_lbl(f"{val:,}", 10, T1, True))
            chart_lay.addLayout(row)

        # 今日键盘 vs 总计键盘 对比
        chart_lay.addSpacing(_s(4))
        chart_lay.addWidget(_lbl("今日 ⌨️  vs  总计 ⌨️", 10, T1, True))
        max_keys = max(1, today_keys, total_keys)
        for label, val, color in [
            ("今日", today_keys, CH[0]),
            ("总计", total_keys, TB),
        ]:
            row = QHBoxLayout()
            row.setSpacing(_s(8))
            row.addWidget(_lbl(label, 10, T2))
            pct_bar = int(val / max_keys * 100)
            bar_container = QWidget()
            bar_container.setFixedHeight(_s(14))
            bar_container.setStyleSheet(
                f"background:{BGB};border-radius:{_s(4)}px;border:none;")
            bar = QWidget(bar_container)
            bar.setFixedSize(max(_s(2), int(bar_container.width() * 0.6 * pct_bar / 100)),
                             _s(14))
            bar.setStyleSheet(
                f"background:{color};border-radius:{_s(4)}px;border:none;")
            row.addWidget(bar_container, 1)
            row.addWidget(_lbl(f"{val:,}", 11, T1, True))
            chart_lay.addLayout(row)

        L.addWidget(chart_card)
        L.addStretch(1)

    # ════════════════════  聊天页  ════════════════════════════
    def _pg_chat(self):
        L=self._cl

        self._chat_scroll=QScrollArea()
        self._chat_scroll.setWidgetResizable(True)
        self._chat_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._chat_scroll.setStyleSheet(
            f"QScrollArea{{border:1px solid {BD};border-radius:{_s(12)}px;background:{CARD};}}"
            f"QScrollBar:vertical{{width:{_s(5)}px;background:{CARD2};}}"
            f"QScrollBar::handle:vertical{{background:{BD};border-radius:{_s(2)}px;}}"
            f"QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical{{height:0px;}}")
        self._chat_content=QWidget()
        self._chat_content.setStyleSheet(f"background:{CARD};border:none;")
        self._chat_layout=QVBoxLayout(self._chat_content)
        self._chat_layout.setContentsMargins(_s(8), _s(8), _s(8), _s(8)); self._chat_layout.setSpacing(_s(6))
        self._chat_layout.addStretch()
        self._chat_scroll.setWidget(self._chat_content)
        L.addWidget(self._chat_scroll,1)

        self._load_chat_history()

        if not self._cs or not self._cs.enabled:
            if self._cs and self._cs.is_first_launch:
                hint=_lbl("首次使用，请先去「设置」页输入你的 API 地址和 Key",10,"#c4784a")
            else:
                hint=_lbl("请先在「设置」页配置 API 后使用聊天",10,T3)
            hint.setAlignment(Qt.AlignCenter); hint.setWordWrap(True)
            hint.setCursor(Qt.PointingHandCursor)
            hint.mousePressEvent = lambda _: self._go("settings")
            L.addSpacing(_s(4)); L.addWidget(hint)

        L.addSpacing(_s(6))
        ir=QHBoxLayout(); ir.setSpacing(_s(6))
        self._chat_input=_MultiLineInput("和我说说话吧~")
        self._chat_input.submitted.connect(self._send_chat)
        ir.addWidget(self._chat_input,1)

        send_btn=QPushButton("发送"); send_btn.setFixedSize(_s(56), _s(36))
        send_btn.setFont(QFont("Microsoft YaHei", _fs(11)))
        send_btn.setStyleSheet(
            f"QPushButton{{background:#e8d0c0;color:{T1};border:none;border-radius:{_s(12)}px;font-weight:bold;}}"
            f"QPushButton:hover{{background:#dcc0b0;}}"
            f"QPushButton:pressed{{background:{CARD2};}}")
        send_btn.clicked.connect(self._send_chat)
        ir.addWidget(send_btn)
        L.addLayout(ir)

        if self._cs:
            mi=self._cs.get_memory_info()
            mem_text=f"记忆：{mi['facts_count']} 条事实 · {mi['recent_count']//2} 轮对话"
            ml=_lbl(mem_text,9,T3); ml.setAlignment(Qt.AlignCenter)
            L.addSpacing(_s(2)); L.addWidget(ml)

    def _load_chat_history(self, scroll_to_bottom: bool = True):
        if not self._cs:
            return
        recent = self._cs._memory.get("recent", [])
        # 显示最近 20 条，记录每条在 recent 中的真实下标
        start = max(0, len(recent) - 20)
        for i in range(start, len(recent)):
            m = recent[i]
            self._add_chat_bubble(m["content"], m["role"] == "user",
                                  msg_index=i, scroll_to_bottom=scroll_to_bottom)

    def _refresh_chat_view(self, keep_scroll: bool = False):
        """清空聊天区域并重新加载历史。keep_scroll=True 时保持当前滚动位置。"""
        saved_pos = 0
        if keep_scroll:
            saved_pos = self._chat_scroll.verticalScrollBar().value()
        # 清除所有气泡（保留末尾的 stretch）
        while self._chat_layout.count() > 1:
            item = self._chat_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
            elif item.layout():
                self._clear_layout(item.layout())
        self._load_chat_history(scroll_to_bottom=not keep_scroll)
        if keep_scroll:
            QTimer.singleShot(60, lambda: self._chat_scroll.verticalScrollBar().setValue(
                min(saved_pos, self._chat_scroll.verticalScrollBar().maximum())))

    def _clear_layout(self, layout):
        """递归清除 layout 内的所有子项"""
        while layout.count():
            item = layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
            elif item.layout():
                self._clear_layout(item.layout())

    def _add_chat_bubble(self, text, is_user, msg_index=-1, scroll_to_bottom=True):
        """
        所有气泡统一用 QLabel + RichText。
        QLabel 会自动根据 setWordWrap+setMaximumWidth 撑开高度，不产生内部滚动。
        URL 通过 setOpenExternalLinks(True) 实现可点击跳转。
        msg_index: 该消息在 recent 中的下标，用于删除（-1 表示实时新增，由当前 recent 长度推算）
        scroll_to_bottom: 是否自动滚动到底部（删除场景中为 False）
        """
        BUBBLE_W = _s(272)
        html_text = (
            f'<span style="font-family:Microsoft YaHei;font-size:10pt;">'
            f'{_text_to_html(text)}</span>'
        )
        bubble = QLabel()
        bubble.setTextFormat(Qt.RichText)
        bubble.setOpenExternalLinks(True)
        bubble.setWordWrap(True)
        bubble.setMaximumWidth(BUBBLE_W)
        bubble.setFont(QFont("Microsoft YaHei", _fs(10)))
        bubble.setText(html_text)
        bubble.setTextInteractionFlags(
            Qt.TextBrowserInteraction | Qt.TextSelectableByMouse
        )
        # 存储消息下标和原始文本，用于右键操作（删除、加入记忆）
        bubble.setProperty("msg_index", msg_index)
        bubble.setProperty("is_user", is_user)
        bubble.setProperty("msg_text", text)
        bubble.setContextMenuPolicy(Qt.CustomContextMenu)
        bubble.customContextMenuRequested.connect(
            lambda pos, b=bubble: self._show_bubble_menu(b, pos))

        if is_user:
            bubble.setStyleSheet(
                "background:#dce8fa;color:#2a4a7a;"
                "border-radius:12px;padding:8px 12px;border:none;")
            row = QHBoxLayout(); row.addStretch(); row.addWidget(bubble)
        else:
            bubble.setStyleSheet(
                f"background:#f0e8e0;color:{T1};"
                "border-radius:12px;padding:8px 12px;border:none;")
            row = QHBoxLayout(); row.addWidget(bubble); row.addStretch()

        idx = self._chat_layout.count() - 1
        self._chat_layout.insertLayout(idx, row)
        if scroll_to_bottom:
            QTimer.singleShot(50, lambda: self._chat_scroll.verticalScrollBar().setValue(
                self._chat_scroll.verticalScrollBar().maximum()))

    def _show_bubble_menu(self, bubble, pos):
        """右键气泡 → 弹出操作菜单（删除 / 加入记忆）"""
        from PyQt5.QtWidgets import QMenu, QAction
        menu = QMenu(self)
        menu.setStyleSheet(
            f"QMenu{{background:{CARD};border:1px solid {BD};border-radius:{_s(8)}px;padding:4px 0;"
            f"font-family:'Microsoft YaHei';font-size:{_s(12)}px;}}"
            f"QMenu::item{{padding:{_s(5)}px {_s(18)}px;color:{T1};border-radius:{_s(5)}px;margin:{_s(1)}px {_s(3)}px;}}"
            f"QMenu::item:selected{{background:#f5ddd0;color:#a04030;}}")
        # 加入记忆
        mem_action = QAction("📌 加入记忆", self)
        mem_action.triggered.connect(lambda: self._add_bubble_to_memory(bubble))
        menu.addAction(mem_action)
        # 删除
        del_action = QAction("🗑️ 删除这条对话", self)
        del_action.triggered.connect(lambda: self._delete_chat_bubble(bubble))
        menu.addAction(del_action)
        menu.exec_(bubble.mapToGlobal(pos))

    def _add_bubble_to_memory(self, bubble):
        """将气泡文本加入事实记忆数据库"""
        if not self._cs:
            return
        text = bubble.property("msg_text")
        if not text or not text.strip():
            return
        self._cs.manual_add_fact(text.strip())
        # 视觉反馈：短暂高亮气泡边框
        is_user = bubble.property("is_user")
        if is_user:
            bubble.setStyleSheet(
                "background:#dce8fa;color:#2a4a7a;"
                "border-radius:12px;padding:8px 12px;"
                "border:2px solid #b09480;")
        else:
            bubble.setStyleSheet(
                f"background:#f0e8e0;color:{T1};"
                "border-radius:12px;padding:8px 12px;"
                "border:2px solid #b09480;")
        # 1.5 秒后恢复原样
        QTimer.singleShot(1500, lambda: self._reset_bubble_style(bubble, is_user))

    def _reset_bubble_style(self, bubble, is_user):
        """恢复气泡的默认样式"""
        try:
            if is_user:
                bubble.setStyleSheet(
                    "background:#dce8fa;color:#2a4a7a;"
                    "border-radius:12px;padding:8px 12px;border:none;")
            else:
                bubble.setStyleSheet(
                    f"background:#f0e8e0;color:{T1};"
                    "border-radius:12px;padding:8px 12px;border:none;")
        except RuntimeError:
            pass  # Qt 对象可能已销毁

    def _delete_chat_bubble(self, bubble):
        """删除指定气泡对应的消息（连同配对消息一起删除）"""
        if not self._cs:
            return
        msg_idx = bubble.property("msg_index")
        is_user = bubble.property("is_user")
        # 调用 chat_service 删除
        if msg_idx is not None and msg_idx >= 0:
            self._cs.remove_single_message(msg_idx)
        # 刷新聊天界面，保持当前滚动位置
        self._refresh_chat_view(keep_scroll=True)

    def _send_chat(self):
        if not hasattr(self,'_chat_input'):
            return
        msg=self._chat_input.toPlainText().strip()
        if not msg:
            return
        self._chat_input.clear()
        # 实时发送的消息，msg_index 暂设 -1，回复后刷新
        self._add_chat_bubble(msg, True, msg_index=-1)

        if self._gs:
            self._gs.record_action("chat")
        if self._ps:
            self._ps.total_chat_times += 1

        if not self._cs or not self._cs.enabled:
            self._add_chat_bubble("还没配置 API 呢~ 去「设置」页填一下吧！", False)
            return

        typing_lbl=_lbl("正在思考...",10,T3)
        typing_lbl.setStyleSheet(f"color:{T3};background:transparent;border:none;padding:{_s(4)}px;")
        idx=self._chat_layout.count()-1
        self._chat_layout.insertWidget(idx, typing_lbl)
        self._pending_typing_lbl=typing_lbl

        def on_reply(reply, error):
            # 从后台线程通过信号安全地发回主线程
            self._chat_reply_signal.emit(reply or "", error or "")

        self._cs.chat(msg, self._ps, callback=on_reply)

    def _on_chat_reply(self, reply, error):
        """信号槽：在主线程中处理 AI 回复"""
        if self._pending_typing_lbl is not None:
            try:
                self._pending_typing_lbl.deleteLater()
            except RuntimeError:
                pass  # Qt C++ 对象已被销毁，忽略
            self._pending_typing_lbl = None
        # ── 无论在哪个 tab，都扫描回复检测动作需求 ──
        if not error and reply:
            self._detect_pending_action(reply)
        # 如果用户已切走聊天页，回复已保存在 memory 中，下次进入聊天页会自动加载
        if not hasattr(self, '_chat_layout') or self._tab != "chat":
            return
        if error:
            self._add_chat_bubble(f"出错了：{error[:100]}", False)
        else:
            self._refresh_chat_view()

    def _detect_pending_action(self, reply: str):
        """扫描 AI 回复，如果提到某个动作相关的关键词，记录为期待动作。
        无匹配时不重置，保留之前已设置的 pending_action。
        """
        import time as _time
        for action, keywords in self._ACTION_KEYWORDS.items():
            if any(kw in reply for kw in keywords):
                self._pending_action = action
                self._pending_action_ts = _time.time()
                return  # 只取第一个匹配

    def notify_action(self, action: str):
        """
        外部调用：用户执行了某个动作（feed/pet/play/sleep）。
        如果该动作匹配 pending_action 且在 5 分钟内，触发 AI 后续回复。
        """
        import time as _time
        if (self._pending_action != action
                or _time.time() - self._pending_action_ts > 300):
            return
        self._pending_action = None  # 消费掉，防止重复触发
        if not self._cs or not self._cs.enabled:
            return
        notify_tpl = self._ACTION_NOTIFY.get(action, "")
        if not notify_tpl:
            return
        # 用用户设定的称呼替换模板中的"用户"
        nickname = self._cs.get_user_nickname()
        notify_msg = notify_tpl.replace("用户", nickname)
        # 以隐藏消息的方式发给 AI，获取后续回复
        def on_reply(reply, error):
            self._action_reply_signal.emit(reply or "", error or "")
        self._cs.chat(notify_msg, self._ps, callback=on_reply)

    def _on_action_reply(self, reply, error):
        """信号槽：处理动作触发的 AI 后续回复"""
        if error or not reply:
            return
        # 通过桌宠气泡展示 AI 对动作的回应
        self.action_bubble.emit(reply)
        # 无论当前在哪个 tab，都刷新聊天记录（回复已保存在 memory 中）
        if hasattr(self, '_chat_layout') and self._tab == "chat":
            self._refresh_chat_view()

    # ════════════════════  设置页  ════════════════════════════
    def _pg_settings(self):
        L = self._cl

        wrapper = QWidget()
        wrapper.setStyleSheet("background:transparent;border:none;")
        S = QVBoxLayout(wrapper)
        S.setContentsMargins(_s(0), _s(0), _s(0), _s(0))
        S.setSpacing(_s(4))

        is_first = self._cs and self._cs.is_first_launch

        # ── 保存初始展开状态（仅首次进入设置页时）──
        if not hasattr(self, '_section_expanded'):
            self._section_expanded = {}

        def _make_section(title, key, default_expanded=False):
            """创建可折叠区域并记住展开状态。"""
            expanded = self._section_expanded.get(key, default_expanded)
            sec = CollapsibleSection(title, expanded=expanded)
            if not hasattr(self, '_sections'):
                self._sections = {}
            self._sections[key] = sec
            return sec

        if not hasattr(self, '_sections'):
            self._sections = {}

        # ════════════════════════════════════════════════════
        # Section 1: API 设置（默认展开）
        # ════════════════════════════════════════════════════
        api_sec = _make_section("🤖 API 设置", "api", default_expanded=True)
        AS = api_sec.content_layout

        config = self._cs.config if self._cs else {"api_url": "", "api_key": "", "model": ""}

        def _input(layout, label, value, placeholder="", is_password=False):
            layout.addWidget(_lbl(label, 11, T2))
            layout.addSpacing(_s(2))
            row = QHBoxLayout(); row.setSpacing(_s(4))
            inp = QLineEdit(value)
            inp.setPlaceholderText(placeholder)
            inp.setFixedHeight(_s(36)); inp.setFont(QFont("Microsoft YaHei", _fs(10)))
            if is_password:
                inp.setEchoMode(QLineEdit.Password)
            inp.setStyleSheet(
                f"QLineEdit{{background:{CARD};border:1.5px solid {BD};border-radius:{_s(10)}px;"
                f"padding:{_s(4)}px {_s(12)}px;color:{T1};}}"
                f"QLineEdit:focus{{border-color:{ACC};}}")
            row.addWidget(inp)
            clr = QPushButton("✕"); clr.setFixedSize(_s(28), _s(36))
            clr.setToolTip("清空此项")
            clr.setStyleSheet(
                f"QPushButton{{background:transparent;color:{T3};border:none;"
                f"font-size:{_s(12)}px;border-radius:{_s(8)}px;}}"
                f"QPushButton:hover{{color:#c06060;background:#fde8e8;}}")
            clr.clicked.connect(inp.clear)
            row.addWidget(clr)
            layout.addLayout(row)
            return inp

        url_ph = "首次使用，请输入你的 API 地址" if is_first else "https://api.openai.com/v1 或中转站地址"
        key_ph = "首次使用，请输入你的 API Key" if is_first else "sk-..."
        self._cfg_url = _input(AS, "API 地址", config.get("api_url", ""), url_ph)
        AS.addSpacing(_s(4))
        self._cfg_key = _input(AS, "API Key", config.get("api_key", ""), key_ph, is_password=True)
        AS.addSpacing(_s(4))
        self._cfg_model = _input(AS, "模型名称", config.get("model", ""),
                                 "gpt-3.5-turbo / deepseek-chat / claude-3.5-sonnet")
        AS.addSpacing(_s(6))

        # no_think 开关
        _nr = QHBoxLayout(); _nr.setSpacing(_s(8))
        self._cfg_no_think = QCheckBox("禁用深度思考 (no_think)")
        self._cfg_no_think.setChecked(config.get("no_think", True))
        self._cfg_no_think.setToolTip(
            "DeepSeek v4 等推理模型会先进行内部推理再输出，"
            "可能因为推理过程太长导致无法正常输出。"
            "勾选此项可在 API 请求中加上 no_think=true，跳过推理步骤。")
        self._cfg_no_think.setFont(QFont("Microsoft YaHei", _fs(11)))
        self._cfg_no_think.setStyleSheet(
            f"QCheckBox{{color:{T2};background:transparent;spacing:{_s(8)}px;}}"
            f"QCheckBox::indicator{{width:{_s(18)}px;height:{_s(18)}px;"
            f"border:1.5px solid {BD};border-radius:{_s(4)}px;background:{CARD};}}"
            f"QCheckBox::indicator:checked{{background:{TB};border-color:{TB};}}")
        _nr.addWidget(self._cfg_no_think); _nr.addStretch()
        AS.addLayout(_nr)
        AS.addSpacing(_s(8))

        # 保存 / 测试按钮
        br = QHBoxLayout(); br.setSpacing(_s(10))
        save_btn = QPushButton("保存设置"); save_btn.setFixedHeight(_s(38))
        save_btn.setFont(QFont("Microsoft YaHei", _fs(11), QFont.Bold))
        save_btn.setStyleSheet(
            f"QPushButton{{background:#e8d0c0;color:{T1};border:none;border-radius:{_s(12)}px;padding:0 {_s(20)}px;}}"
            f"QPushButton:hover{{background:#dcc0b0;}}")
        save_btn.clicked.connect(self._save_settings)
        br.addWidget(save_btn)
        test_btn = QPushButton("测试连接"); test_btn.setFixedHeight(_s(38))
        test_btn.setFont(QFont("Microsoft YaHei", _fs(11)))
        test_btn.setStyleSheet(
            f"QPushButton{{background:{CARD};color:{T2};border:1.5px solid {BD};border-radius:{_s(12)}px;padding:0 {_s(20)}px;}}"
            f"QPushButton:hover{{background:{BGB};}}")
        test_btn.clicked.connect(self._test_api)
        br.addWidget(test_btn)
        AS.addLayout(br)
        AS.addSpacing(_s(4))
        status = "已配置" if (self._cs and self._cs.enabled) else "未配置"
        self._cfg_status = _lbl(f"当前状态：{status}", 10, T2)
        self._cfg_status.setWordWrap(True)
        AS.addWidget(self._cfg_status)

        S.addWidget(api_sec)

        # ════════════════════════════════════════════════════
        # Section 2: 工具入口
        # ════════════════════════════════════════════════════
        tools_sec = _make_section("🔧 工具入口", "tools")
        TS = tools_sec.content_layout

        mem_btn = QPushButton("📝 记忆管理"); mem_btn.setFixedHeight(_s(42))
        mem_btn.setFont(QFont("Microsoft YaHei", _fs(12), QFont.Bold))
        mem_btn.setStyleSheet(
            f"QPushButton{{background:{CARD};color:{T1};border:1.5px solid {BD};border-radius:{_s(12)}px;padding:0 {_s(20)}px;}}"
            f"QPushButton:hover{{background:{BGB};border-color:{BD2};}}"
            f"QPushButton:pressed{{background:{CARD2};}}")
        mem_btn.clicked.connect(self._open_memory_window)
        TS.addWidget(mem_btn)
        if self._cs:
            mi = self._cs.get_memory_info()
            TS.addSpacing(_s(4))
            TS.addWidget(_lbl(f"{mi['facts_count']} 条记忆  ·  {mi['recent_count'] // 2} 轮对话", 9, T3))

        TS.addSpacing(_s(8))
        clip_btn = QPushButton("📋 剪贴板"); clip_btn.setFixedHeight(_s(42))
        clip_btn.setFont(QFont("Microsoft YaHei", _fs(12), QFont.Bold))
        clip_btn.setStyleSheet(
            f"QPushButton{{background:{CARD};color:{T1};border:1.5px solid {BD};border-radius:{_s(12)}px;padding:0 {_s(20)}px;}}"
            f"QPushButton:hover{{background:{BGB};border-color:{BD2};}}"
            f"QPushButton:pressed{{background:{CARD2};}}")
        clip_btn.clicked.connect(self._open_clipboard_window)
        TS.addWidget(clip_btn)

        S.addWidget(tools_sec)

        # ════════════════════════════════════════════════════
        # Section 3: 窗口置顶
        # ════════════════════════════════════════════════════
        pin_sec = _make_section("📌 窗口置顶", "pinner")
        PS = pin_sec.content_layout

        from src.window_pinner import WindowPinner
        _pinner_cfg = WindowPinner._load_config()

        # 启用开关
        _perow = QHBoxLayout(); _perow.setSpacing(_s(8))
        self._pin_enable_cb = QCheckBox("开启窗口置顶管理")
        self._pin_enable_cb.setChecked(_pinner_cfg.get("enabled", True))
        self._pin_enable_cb.setFont(QFont("Microsoft YaHei", _fs(11)))
        self._pin_enable_cb.setStyleSheet(
            f"QCheckBox{{color:{T1};background:transparent;spacing:{_s(8)}px;}}"
            f"QCheckBox::indicator{{width:{_s(18)}px;height:{_s(18)}px;"
            f"border:1.5px solid {BD};border-radius:{_s(4)}px;background:{CARD};}}"
            f"QCheckBox::indicator:checked{{background:{TB};border-color:{TB};}}")
        _perow.addWidget(self._pin_enable_cb); _perow.addStretch()
        PS.addLayout(_perow)
        PS.addSpacing(_s(6))

        # 热键输入
        PS.addWidget(_lbl("置顶热键（格式如 ctrl+t、ctrl+shift+p）", 10, T2))
        PS.addSpacing(_s(2))
        _pkr = QHBoxLayout(); _pkr.setSpacing(_s(6))
        self._pin_hotkey_input = QLineEdit(_pinner_cfg.get("hotkey_pin", "ctrl+t"))
        self._pin_hotkey_input.setPlaceholderText("ctrl+t")
        self._pin_hotkey_input.setFixedHeight(_s(34))
        self._pin_hotkey_input.setFont(QFont("Microsoft YaHei", _fs(10)))
        self._pin_hotkey_input.setStyleSheet(
            f"QLineEdit{{background:{CARD};border:1.5px solid {BD};border-radius:{_s(8)}px;"
            f"padding:{_s(2)}px {_s(10)}px;color:{T1};}}"
            f"QLineEdit:focus{{border-color:{ACC};}}")
        _pkr.addWidget(self._pin_hotkey_input)
        apply_btn = QPushButton("应用")
        apply_btn.setFixedSize(_s(50), _s(34))
        apply_btn.setFont(QFont("Microsoft YaHei", _fs(10)))
        apply_btn.setStyleSheet(
            f"QPushButton{{background:#e8d0c0;color:{T1};border:none;border-radius:{_s(8)}px;}}"
            f"QPushButton:hover{{background:#dcc0b0;}}")
        apply_btn.clicked.connect(self._save_pinner_config)
        _pkr.addWidget(apply_btn)
        PS.addLayout(_pkr)
        PS.addSpacing(_s(2))
        PS.addWidget(_lbl("按 Ctrl+T 钉住前台窗口，再按取消。修改后需点「应用」生效。", 9, T3))

        # 边框颜色
        PS.addSpacing(_s(8))
        PS.addWidget(_lbl("边框颜色 (#RRGGBB)", 10, T2))
        PS.addSpacing(_s(2))
        _clr_row = QHBoxLayout(); _clr_row.setSpacing(_s(6))
        self._pin_color_input = QLineEdit(_pinner_cfg.get("frame_color", "#0080ff"))
        self._pin_color_input.setFixedHeight(_s(32))
        self._pin_color_input.setFont(QFont("Microsoft YaHei", _fs(10)))
        self._pin_color_input.setStyleSheet(self._pin_hotkey_input.styleSheet())
        _clr_row.addWidget(self._pin_color_input); _clr_row.addStretch()
        PS.addLayout(_clr_row)

        self._pin_enable_cb.stateChanged.connect(self._save_pinner_config)
        self._pin_color_input.editingFinished.connect(self._save_pinner_config)

        S.addWidget(pin_sec)

        # ════════════════════════════════════════════════════
        # Section 4: 休息提醒
        # ════════════════════════════════════════════════════
        rest_sec = _make_section("🛌 休息提醒", "rest")
        RS = rest_sec.content_layout

        from src import rest_reminder_store
        from src.rest_reminder import DEFAULT_CONFIG as REST_DEFAULT
        _rest_cfg = rest_reminder_store.load_rest_reminder_config()
        if _rest_cfg is None:
            _rest_cfg = dict(REST_DEFAULT)

        _erow = QHBoxLayout(); _erow.setSpacing(_s(8))
        self._rest_enable_cb = QCheckBox("开启久坐提醒")
        self._rest_enable_cb.setChecked(_rest_cfg.get("enabled", True))
        self._rest_enable_cb.setFont(QFont("Microsoft YaHei", _fs(11)))
        self._rest_enable_cb.setStyleSheet(
            f"QCheckBox{{color:{T1};background:transparent;spacing:{_s(8)}px;}}"
            f"QCheckBox::indicator{{width:{_s(18)}px;height:{_s(18)}px;"
            f"border:1.5px solid {BD};border-radius:{_s(4)}px;background:{CARD};}}"
            f"QCheckBox::indicator:checked{{background:{TB};border-color:{TB};}}")
        _erow.addWidget(self._rest_enable_cb); _erow.addStretch()
        RS.addLayout(_erow)
        RS.addSpacing(_s(6))

        RS.addWidget(_lbl("连续工作提醒间隔", 10, T2))
        RS.addSpacing(_s(2))
        _wd_row = QHBoxLayout(); _wd_row.setSpacing(_s(6))
        self._rest_work_duration = QComboBox()
        self._rest_work_duration.addItems(["1 分钟", "10 分钟", "20 分钟", "30 分钟", "45 分钟", "60 分钟"])
        _current_work = _rest_cfg.get("work_duration", 45)
        _idx_map = {1: 0, 10: 1, 20: 2, 30: 3, 45: 4, 60: 5}
        self._rest_work_duration.setCurrentIndex(_idx_map.get(_current_work, 4))
        self._rest_work_duration.setFixedHeight(_s(32))
        self._rest_work_duration.setFont(QFont("Microsoft YaHei", _fs(10)))
        self._rest_work_duration.setStyleSheet(
            f"QComboBox{{background:{CARD};border:1.5px solid {BD};border-radius:{_s(8)}px;"
            f"padding:{_s(2)}px {_s(10)}px;color:{T1};}}"
            f"QComboBox::drop-down{{border:none;}}"
            f"QComboBox QAbstractItemView{{background:{CARD};color:{T1};"
            f"border:1px solid {BD};border-radius:{_s(6)}px;selection-background-color:#dce8fa;}}")
        _wd_row.addWidget(self._rest_work_duration); _wd_row.addStretch()
        RS.addLayout(_wd_row)
        RS.addSpacing(_s(6))

        RS.addWidget(_lbl("每次休息时长", 10, T2))
        RS.addSpacing(_s(2))
        _rd_row = QHBoxLayout(); _rd_row.setSpacing(_s(6))
        self._rest_rest_duration = QComboBox()
        self._rest_rest_duration.addItems(["1 分钟", "3 分钟", "5 分钟", "10 分钟", "15 分钟"])
        _current_rest = _rest_cfg.get("rest_duration", 5)
        _rd_idx = {1: 0, 3: 1, 5: 2, 10: 3, 15: 4}
        self._rest_rest_duration.setCurrentIndex(_rd_idx.get(_current_rest, 2))
        self._rest_rest_duration.setFixedHeight(_s(32))
        self._rest_rest_duration.setFont(QFont("Microsoft YaHei", _fs(10)))
        self._rest_rest_duration.setStyleSheet(self._rest_work_duration.styleSheet())
        _rd_row.addWidget(self._rest_rest_duration); _rd_row.addStretch()
        RS.addLayout(_rd_row)

        self._rest_enable_cb.stateChanged.connect(self._save_rest_config)
        self._rest_work_duration.currentIndexChanged.connect(self._save_rest_config)
        self._rest_rest_duration.currentIndexChanged.connect(self._save_rest_config)

        S.addWidget(rest_sec)

        # ════════════════════════════════════════════════════
        # Section 5: 大脑设置
        # ════════════════════════════════════════════════════
        brain_sec = _make_section("🧠 自主思考", "brain")
        BS = brain_sec.content_layout

        _brain_cfg = self._load_brain_config()

        _brow = QHBoxLayout(); _brow.setSpacing(_s(8))
        self._brain_enable_cb = QCheckBox("开启自主思考（宠物大脑）")
        self._brain_enable_cb.setChecked(_brain_cfg.get("enabled", True))
        self._brain_enable_cb.setFont(QFont("Microsoft YaHei", _fs(11)))
        self._brain_enable_cb.setStyleSheet(
            f"QCheckBox{{color:{T1};background:transparent;spacing:{_s(8)}px;}}"
            f"QCheckBox::indicator{{width:{_s(18)}px;height:{_s(18)}px;"
            f"border:1.5px solid {BD};border-radius:{_s(4)}px;background:{CARD};}}"
            f"QCheckBox::indicator:checked{{background:{TB};border-color:{TB};}}")
        _brow.addWidget(self._brain_enable_cb); _brow.addStretch()
        BS.addLayout(_brow)
        BS.addSpacing(_s(4))
        BS.addWidget(_lbl("宠物会通过键盘鼠标感知你的活动，自主决定说话、休息、给奖励等。", 9, T3))
        BS.addSpacing(_s(6))

        # 思考频率
        BS.addWidget(_lbl("思考频率", 10, T2))
        BS.addSpacing(_s(2))
        _freq_row = QHBoxLayout(); _freq_row.setSpacing(_s(6))
        self._brain_interval = QComboBox()
        self._brain_interval.addItems(["每 1 分钟", "每 5 分钟", "每 10 分钟", "每 半小时", "每 1 小时"])
        _current_interval = _brain_cfg.get("brain_interval", 300)
        _freq_map = {60: 0, 300: 1, 600: 2, 1800: 3, 3600: 4}
        self._brain_interval.setCurrentIndex(_freq_map.get(_current_interval, 1))
        self._brain_interval.setFixedHeight(_s(32))
        self._brain_interval.setFont(QFont("Microsoft YaHei", _fs(10)))
        self._brain_interval.setStyleSheet(
            f"QComboBox{{background:{CARD};border:1.5px solid {BD};border-radius:{_s(8)}px;"
            f"padding:{_s(2)}px {_s(10)}px;color:{T1};}}"
            f"QComboBox::drop-down{{border:none;}}"
            f"QComboBox QAbstractItemView{{background:{CARD};color:{T1};"
            f"border:1px solid {BD};border-radius:{_s(6)}px;selection-background-color:#dce8fa;}}")
        _freq_row.addWidget(self._brain_interval); _freq_row.addStretch()
        BS.addLayout(_freq_row)
        BS.addSpacing(_s(6))

        # 活动总结间隔
        BS.addWidget(_lbl("活动总结间隔", 10, T2))
        BS.addSpacing(_s(2))
        _sum_row = QHBoxLayout(); _sum_row.setSpacing(_s(6))
        self._brain_summary_interval = QComboBox()
        self._brain_summary_interval.addItems(["每 5 分钟", "每 10 分钟", "每 15 分钟", "每 30 分钟", "每 1 小时"])
        _current_summary = _brain_cfg.get("summary_interval", 600)
        _sum_map = {300: 0, 600: 1, 900: 2, 1800: 3, 3600: 4}
        self._brain_summary_interval.setCurrentIndex(_sum_map.get(_current_summary, 1))
        self._brain_summary_interval.setFixedHeight(_s(32))
        self._brain_summary_interval.setFont(QFont("Microsoft YaHei", _fs(10)))
        self._brain_summary_interval.setStyleSheet(self._brain_interval.styleSheet())
        _sum_row.addWidget(self._brain_summary_interval); _sum_row.addStretch()
        BS.addLayout(_sum_row)
        BS.addSpacing(_s(6))

        # 闲置睡眠
        BS.addWidget(_lbl("闲置多久自动睡觉", 10, T2))
        BS.addSpacing(_s(2))
        _slp_row = QHBoxLayout(); _slp_row.setSpacing(_s(6))
        self._brain_sleep_idle = QComboBox()
        self._brain_sleep_idle.addItems(["3 分钟", "5 分钟", "10 分钟", "15 分钟"])
        _current_sleep = _brain_cfg.get("sleep_idle_threshold", 300)
        _slp_map = {180: 0, 300: 1, 600: 2, 900: 3}
        self._brain_sleep_idle.setCurrentIndex(_slp_map.get(_current_sleep, 1))
        self._brain_sleep_idle.setFixedHeight(_s(32))
        self._brain_sleep_idle.setFont(QFont("Microsoft YaHei", _fs(10)))
        self._brain_sleep_idle.setStyleSheet(self._brain_interval.styleSheet())
        _slp_row.addWidget(self._brain_sleep_idle); _slp_row.addStretch()
        BS.addLayout(_slp_row)
        BS.addSpacing(_s(6))

        # 记忆压缩阈值
        BS.addWidget(_lbl("记忆压缩阈值", 10, T2))
        BS.addSpacing(_s(2))
        _ct_row = QHBoxLayout(); _ct_row.setSpacing(_s(6))
        self._brain_compact_threshold = QComboBox()
        self._brain_compact_threshold.addItems(["5 条", "10 条", "15 条", "20 条", "30 条", "50 条"])
        _current_ct = _brain_cfg.get("compact_threshold", 10)
        _ct_map = {5: 0, 10: 1, 15: 2, 20: 3, 30: 4, 50: 5}
        self._brain_compact_threshold.setCurrentIndex(_ct_map.get(_current_ct, 1))
        self._brain_compact_threshold.setFixedHeight(_s(32))
        self._brain_compact_threshold.setFont(QFont("Microsoft YaHei", _fs(10)))
        self._brain_compact_threshold.setStyleSheet(self._brain_interval.styleSheet())
        _ct_row.addWidget(self._brain_compact_threshold); _ct_row.addStretch()
        BS.addLayout(_ct_row)

        self._brain_enable_cb.stateChanged.connect(self._save_brain_config)
        self._brain_interval.currentIndexChanged.connect(self._save_brain_config)
        self._brain_summary_interval.currentIndexChanged.connect(self._save_brain_config)
        self._brain_sleep_idle.currentIndexChanged.connect(self._save_brain_config)
        self._brain_compact_threshold.currentIndexChanged.connect(self._save_brain_config)

        S.addWidget(brain_sec)

        # ════════════════════════════════════════════════════
        # Footer: 赞赏 + 关于（始终可见）
        # ════════════════════════════════════════════════════
        S.addSpacing(_s(8))
        S.addWidget(_div())
        S.addSpacing(_s(8))
        footer = QHBoxLayout(); footer.setContentsMargins(_s(10), _s(0), _s(10), _s(0))

        # 左栏：赞赏
        left_col = QVBoxLayout(); left_col.setSpacing(_s(10))
        left_col.setAlignment(Qt.AlignCenter)
        _qr_path = _asset("shoukuanma.jpg")
        if os.path.exists(_qr_path):
            tip_title = _lbl("☕ 请作者喝杯咖啡", 9, T2)
            tip_title.setAlignment(Qt.AlignCenter)
            left_col.addWidget(tip_title)
            left_col.addSpacing(_s(4))
            qr_img = QImage(_qr_path)
            bg_c = QColor(BG)
            for y in range(qr_img.height()):
                for x in range(qr_img.width()):
                    px = QColor(qr_img.pixel(x, y))
                    if px.red() > 200 and px.green() > 200 and px.blue() > 200:
                        qr_img.setPixelColor(x, y, bg_c)
            qr_lbl = QLabel()
            qr_sz = _s(120)
            _dpr = QApplication.primaryScreen().devicePixelRatio()
            qr_pix = QPixmap.fromImage(qr_img).scaled(
                int(qr_sz * _dpr), int(qr_sz * _dpr),
                Qt.KeepAspectRatio, Qt.SmoothTransformation)
            qr_pix.setDevicePixelRatio(_dpr)
            qr_lbl.setPixmap(qr_pix)
            qr_lbl.setFixedSize(qr_sz, qr_sz)
            qr_lbl.setAlignment(Qt.AlignCenter)
            qr_lbl.setStyleSheet("background:transparent;border:none;")
            left_col.addWidget(qr_lbl, 0, Qt.AlignCenter)
        footer.addLayout(left_col)

        # 竖分割线
        vdiv = QFrame(); vdiv.setFrameShape(QFrame.VLine)
        vdiv.setStyleSheet(f"color:{BD};")
        vdiv.setFixedWidth(_s(1))
        footer.addSpacing(_s(12)); footer.addWidget(vdiv); footer.addSpacing(_s(12))

        # 右栏：关于
        right_col = QVBoxLayout(); right_col.setSpacing(_s(16))
        right_col.setAlignment(Qt.AlignTop)
        right_col.setContentsMargins(_s(0), _s(48), _s(0), _s(0))
        about_ver = _lbl("版本号：v1.0.1", 9, T3)
        about_ver.setAlignment(Qt.AlignLeft)
        right_col.addWidget(about_ver)
        about_author = _lbl("by  WWW.没有COM", 9, T2)
        about_author.setAlignment(Qt.AlignLeft)
        right_col.addWidget(about_author)
        wx_row = QHBoxLayout(); wx_row.setSpacing(_s(4))
        wx_icon = QLabel()
        _w, _h = _s(18), _s(16)
        wx_pix = QPixmap(_w, _h); wx_pix.fill(QColor(0, 0, 0, 0))
        _k = _w / 18.0
        _p = QPainter(wx_pix)
        _p.setRenderHint(QPainter.Antialiasing)
        _p.setPen(QPen(QColor("#07c160"), 1.4 * _k)); _p.setBrush(Qt.NoBrush)
        p1 = QPainterPath()
        p1.addRoundedRect(0.8 * _k, 3.0 * _k, 10.0 * _k, 8.0 * _k, 3.0 * _k, 3.0 * _k)
        p1.moveTo(3.5 * _k, 11.0 * _k); p1.lineTo(1.5 * _k, 14.0 * _k)
        _p.drawPath(p1)
        _p.setPen(Qt.NoPen); _p.setBrush(QBrush(QColor("#07c160")))
        _p.drawEllipse(round(3 * _k), round(5 * _k), round(2 * _k), round(2 * _k))
        _p.drawEllipse(round(7 * _k), round(5 * _k), round(2 * _k), round(2 * _k))
        _p.setPen(QPen(QColor("#07c160"), 1.2 * _k)); _p.setBrush(Qt.NoBrush)
        p2 = QPainterPath()
        p2.addRoundedRect(7.5 * _k, 0.8 * _k, 9.5 * _k, 7.5 * _k, 2.8 * _k, 2.8 * _k)
        p2.moveTo(14.5 * _k, 8.3 * _k); p2.lineTo(16.0 * _k, 11.0 * _k)
        _p.drawPath(p2)
        _p.setPen(Qt.NoPen); _p.setBrush(QBrush(QColor("#07c160")))
        _p.drawEllipse(round(10 * _k), round(3 * _k), round(2 * _k), round(2 * _k))
        _p.drawEllipse(round(13 * _k), round(3 * _k), round(2 * _k), round(2 * _k))
        _p.end()
        wx_icon.setPixmap(wx_pix); wx_icon.setFixedSize(_w, _h)
        wx_icon.setStyleSheet("background:transparent;border:none;")
        wx_row.addWidget(wx_icon)
        wx_id = _lbl("xy12981118", 9, T3)
        wx_id.setStyleSheet(f"color:{T3};background:transparent;border:none;padding:0;margin:0;")
        wx_row.addWidget(wx_id); wx_row.addStretch()
        right_col.addLayout(wx_row)
        footer.addLayout(right_col)

        S.addLayout(footer)
        S.addStretch(2)

        L.addWidget(wrapper, 1)

    def _open_memory_window(self):
        if not self._cs:
            return
        self.hide()
        from src.knowledge_hub import KnowledgeHub
        self._mem_win = KnowledgeHub(self._cs, parent_panel=self, parent=None)
        self._mem_win.show()

    def _open_clipboard_window(self):
        """通过 parent (PetWindow) 打开剪贴板窗口。"""
        self.hide()
        pw = self.parent()
        if pw and hasattr(pw, '_show_clipboard_window'):
            pw._show_clipboard_window()

    def _save_pinner_config(self):
        """窗口置顶配置变更时立即保存并通知 MainWindow。"""
        try:
            enabled = self._pin_enable_cb.isChecked()
            hotkey = self._pin_hotkey_input.text().strip()
            color = self._pin_color_input.text().strip()

            # 验证 hotkey 格式
            from src.window_pinner import WindowPinner
            pinner = WindowPinner.__new__(WindowPinner)
            mods, vk = pinner._parse_hotkey(hotkey)
            if mods == 0 or vk == 0:
                self._pin_hotkey_input.setStyleSheet(
                    f"QLineEdit{{background:{CARD};border:1.5px solid #e06060;border-radius:{_s(8)}px;"
                    f"padding:{_s(2)}px {_s(10)}px;color:{T1};}}")
                return
            # 恢复样式
            self._pin_hotkey_input.setStyleSheet(
                f"QLineEdit{{background:{CARD};border:1.5px solid {BD};border-radius:{_s(8)}px;"
                f"padding:{_s(2)}px {_s(10)}px;color:{T1};}}"
                f"QLineEdit:focus{{border-color:{ACC};}}")

            # 验证颜色格式
            if not (len(color) == 7 and color.startswith("#")):
                color = "#0080ff"

            cfg = {"enabled": enabled, "hotkey_pin": hotkey, "frame_color": color}

            # 保存到文件
            from src.user_data import get_user_file
            import json
            path = get_user_file("pinner_config.json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump(cfg, f, ensure_ascii=False, indent=2)

            self.pinner_config_changed.emit(cfg)
        except Exception:
            pass

    def _save_rest_config(self):
        """休息提醒配置变更时立即保存（切换 tab 时不丢失）。"""
        try:
            wd_text = self._rest_work_duration.currentText()
            wd = int(wd_text.replace(" 分钟", ""))
            rd_text = self._rest_rest_duration.currentText()
            rd = int(rd_text.replace(" 分钟", ""))
            from src.rest_reminder import DEFAULT_CONFIG as REST_DEFAULT
            from src import rest_reminder_store
            rest_cfg = {
                "enabled": self._rest_enable_cb.isChecked(),
                "work_duration": wd,
                "rest_duration": rd,
                "idle_reset_threshold": REST_DEFAULT["idle_reset_threshold"],
                "snooze_duration": REST_DEFAULT["snooze_duration"],
            }
            rest_reminder_store.save_rest_reminder_config(rest_cfg)
            self.rest_config_changed.emit(rest_cfg)
        except Exception:
            pass

    def _load_brain_config(self) -> dict:
        """加载大脑配置（默认值兜底，并规范化旧版本残留值）。"""
        import json
        from src.user_data import get_user_file
        VALID_BRAIN = {60, 300, 600, 1800, 3600}
        VALID_SUMMARY = {300, 600, 900, 1800, 3600}
        VALID_SLEEP = {180, 300, 600, 900}
        DEFAULTS = {"enabled": True, "brain_interval": 300, "summary_interval": 600, "sleep_idle_threshold": 300, "compact_threshold": 10}
        path = get_user_file("brain_config.json")
        cfg = dict(DEFAULTS)
        try:
            if os.path.exists(path):
                with open(path, "r", encoding="utf-8") as f:
                    loaded = json.load(f)
                if isinstance(loaded, dict):
                    cfg.update(loaded)
        except Exception:
            pass
        # 规范化：剔除不在合法集合中的旧版本残留值
        normalized = False
        if cfg.get("brain_interval") not in VALID_BRAIN:
            cfg["brain_interval"] = DEFAULTS["brain_interval"]
            normalized = True
        if cfg.get("summary_interval") not in VALID_SUMMARY:
            cfg["summary_interval"] = DEFAULTS["summary_interval"]
            normalized = True
        if cfg.get("sleep_idle_threshold") not in VALID_SLEEP:
            cfg["sleep_idle_threshold"] = DEFAULTS["sleep_idle_threshold"]
            normalized = True
        if normalized:
            try:
                with open(path, "w", encoding="utf-8") as f:
                    json.dump(cfg, f, ensure_ascii=False, indent=2)
            except Exception:
                pass
        return cfg

    def _save_brain_config(self):
        """大脑配置变更时立即保存。"""
        try:
            import re

            interval_text = self._brain_interval.currentText()
            if "半小时" in interval_text:
                interval = 1800
            elif "小时" in interval_text:
                nums = re.findall(r'\d+', interval_text)
                interval = int(nums[0]) * 3600 if nums else 3600
            elif "分钟" in interval_text:
                nums = re.findall(r'\d+', interval_text)
                interval = int(nums[0]) * 60 if nums else 300
            else:
                nums = re.findall(r'\d+', interval_text)
                interval = int(nums[0]) if nums else 300

            summary_text = self._brain_summary_interval.currentText()
            if "半小时" in summary_text:
                summary_sec = 1800
            elif "小时" in summary_text:
                nums_s = re.findall(r'\d+', summary_text)
                summary_sec = int(nums_s[0]) * 3600 if nums_s else 3600
            elif "分钟" in summary_text:
                nums_s = re.findall(r'\d+', summary_text)
                summary_sec = int(nums_s[0]) * 60 if nums_s else 600
            else:
                nums_s = re.findall(r'\d+', summary_text)
                summary_sec = int(nums_s[0]) * 60 if nums_s else 600

            sleep_text = self._brain_sleep_idle.currentText()
            nums_sl = re.findall(r'\d+', sleep_text)
            sleep_sec = int(nums_sl[0]) * 60 if nums_sl else 300

            ct_text = self._brain_compact_threshold.currentText()
            ct_nums = re.findall(r'\d+', ct_text)
            compact_threshold = int(ct_nums[0]) if ct_nums else 10

            brain_cfg = {
                "enabled": self._brain_enable_cb.isChecked(),
                "brain_interval": interval,
                "summary_interval": summary_sec,
                "sleep_idle_threshold": sleep_sec,
                "compact_threshold": compact_threshold,
            }
            import json
            from src.user_data import get_user_file
            path = get_user_file("brain_config.json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump(brain_cfg, f, ensure_ascii=False, indent=2)
            self.brain_config_changed.emit(brain_cfg)
        except Exception:
            pass

    def _save_settings(self):
        # ── 保存休息提醒配置（不受 API 状态影响）──
        try:
            wd_text = self._rest_work_duration.currentText()
            wd = int(wd_text.replace(" 分钟", ""))
            rd_text = self._rest_rest_duration.currentText()
            rd = int(rd_text.replace(" 分钟", ""))
            from src.rest_reminder import DEFAULT_CONFIG as REST_DEFAULT
            from src import rest_reminder_store
            rest_cfg = {
                "enabled": self._rest_enable_cb.isChecked(),
                "work_duration": wd,
                "rest_duration": rd,
                "idle_reset_threshold": REST_DEFAULT["idle_reset_threshold"],
                "snooze_duration": REST_DEFAULT["snooze_duration"],
            }
            rest_reminder_store.save_rest_reminder_config(rest_cfg)
            self.rest_config_changed.emit(rest_cfg)
        except Exception:
            pass

        if not self._cs:
            return
        self._cs.update_config(
            self._cfg_url.text(),
            self._cfg_key.text(),
            self._cfg_model.text(),
            no_think=self._cfg_no_think.isChecked(),
        )
        status="已配置" if self._cs.enabled else "未配置"
        self._cfg_status.setText(f"当前状态：{status}")

    def _test_api(self):
        if not self._cs:
            return
        self._save_settings()
        if not self._cs.enabled:
            self._cfg_status.setText("请先填写 API 地址和 Key")
            return
        self._cfg_status.setText("测试中...")

        def on_result(success, error):
            if success:
                self._test_result_signal.emit("ok|")
            else:
                self._test_result_signal.emit(f"err|{str(error)}")

        self._cs.test_connection(callback=on_result)

    def _on_test_result(self, text):
        """信号槽：在主线程展示测试结果（更新状态标签 + 聊天气泡）"""
        ok = text.startswith("ok|")
        detail = text[len("ok|"):] if ok else text[len("err|"):]

        # 更新设置页状态标签（可能已因切换 tab 被销毁）
        try:
            if hasattr(self, '_cfg_status') and self._cfg_status:
                self._cfg_status.setText("✅ 连接成功" if ok else "❌ 连接失败")
        except RuntimeError:
            pass

        # 切到聊天页，弹出气泡（面板隐藏时跳过 UI 操作）
        if not self.isVisible():
            return
        self._go("chat")

        def _show_bubble():
            if not self.isVisible():
                return
            if ok:
                self._add_chat_bubble("嗵在这里！", False)
            else:
                reason_html = (
                    f'<span style="font-family:Microsoft YaHei;font-size:10pt;">'
                    f'你的配置'
                    f'<span style="font-size:8pt;color:#a06040;"> ({detail[:80]})</span>'
                    f'有些奇怪，嗵找不到你！</span>'
                )
                self._add_chat_bubble_html(reason_html, False)

        QTimer.singleShot(30, _show_bubble)

    def _add_chat_bubble_html(self, html_text, is_user):
        """直接传入 HTML 内容的气泡（供内部使用）"""
        BUBBLE_W = _s(272)
        bubble = QLabel()
        bubble.setTextFormat(Qt.RichText)
        bubble.setOpenExternalLinks(False)
        bubble.setWordWrap(True)
        bubble.setMaximumWidth(BUBBLE_W)
        bubble.setFont(QFont("Microsoft YaHei", _fs(10)))
        bubble.setText(html_text)
        bubble.setContextMenuPolicy(Qt.CustomContextMenu)
        bubble.customContextMenuRequested.connect(
            lambda pos, b=bubble: self._show_bubble_menu(b, pos))
        bubble.setProperty("msg_index", -1)
        bubble.setProperty("is_user", is_user)
        if is_user:
            bubble.setStyleSheet(
                "background:#dce8fa;color:#2a4a7a;"
                "border-radius:12px;padding:8px 12px;border:none;")
            row = QHBoxLayout(); row.addStretch(); row.addWidget(bubble)
        else:
            bubble.setStyleSheet(
                f"background:#f0e8e0;color:{T1};"
                "border-radius:12px;padding:8px 12px;border:none;")
            row = QHBoxLayout(); row.addWidget(bubble); row.addStretch()
        if hasattr(self, '_chat_layout'):
            idx = self._chat_layout.count() - 1
            self._chat_layout.insertLayout(idx, row)
            QTimer.singleShot(50, lambda: self._chat_scroll.verticalScrollBar().setValue(
                self._chat_scroll.verticalScrollBar().maximum()))

    # ════════════════════  回调  ══════════════════════════════
    def _pick_av(self):
        p,_=QFileDialog.getOpenFileName(self,"选择头像","","图片 (*.png *.jpg *.jpeg *.webp *.bmp)")
        if p: self._avatar.load_custom(p)
    def _rename(self):
        n,ok=QInputDialog.getText(self,"修改名字","新名字：",text=self.name_label.text())
        if ok and n.strip(): nm=n.strip()[:12]; self.name_label.setText(nm); self.rename_requested.emit(nm)
    def _sign(self):
        if not self._gs: return
        r=self._gs.do_sign_in(); self._si.setText(r["msg"]); self._upd_sign(); self._coin.setText(f"💰 {self._gs.coins}")
    def _upd_sign(self):
        if self._gs and not self._gs.can_sign_in(): self._sb.setEnabled(False); self._sb.setText("已签到")
        else: self._sb.setEnabled(True); self._sb.setText("签到")
    def _claim(self,tid):
        if self._gs: self._gs.claim_task(tid); self._coin.setText(f"💰 {self._gs.coins}"); self._go("tasks")

    # ════════════════════  刷新  ══════════════════════════════
    def update_status(self,state,input_state=None,active_duration_min:float=0.0):
        self._ps=state
        if input_state is not None:
            self._is = input_state
        if self._gs: self._coin.setText(f"💰 {self._gs.coins}")
        if self._tab!="status": return
        if not hasattr(self,'name_label'): return
        self.name_label.setText(state.name)
        self._lv.setText(f"Lv.{state.level}")
        self.mood_label.setText(state.get_status_text())
        from src.pet_state import PetMood
        mk={PetMood.HAPPY:"happy",PetMood.NORMAL:"normal",PetMood.SAD:"sad",PetMood.HUNGRY:"hungry",PetMood.SLEEPY:"sleepy",PetMood.SLEEPING:"sleeping"}.get(state.current_mood,"normal")
        self._avatar.set_mood(mk)
        em=state.level*100; self._ev.setText(f"{int(state.exp)}/{em}"); self._eb.set_value(int(state.exp/em*100))
        for k,v in [("energy",state.energy),("happy",state.happiness),("playful",state.playfulness),("inspire",state.inspiration)]:
            self._bars[k].set_value(int(v)); self._vl[k].setText(str(int(v)))
        # 连续工作时间
        if active_duration_min > 1:
            mins = int(active_duration_min)
            h = mins // 60
            if h > 0:
                self._work_dur_label.setText(f"{h} 小时 {mins % 60} 分")
            else:
                self._work_dur_label.setText(f"{mins} 分钟")
        else:
            self._work_dur_label.setText("—")
        self.info_label.setText(f"出生 {int(state.age_days)+1} 天  ·  喂食 {getattr(state,'total_feed_times',0)} 次")
        self._upd_sign()

    def paintEvent(self,_): pass
