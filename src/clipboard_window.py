"""
剪贴板历史窗口 —— 独立 frameless 窗口，查看/管理复制的文本历史。
遵循 knowledge_hub.py 的窗口模式。
"""
import time
from datetime import datetime

from PyQt5.QtCore import Qt, QPoint
from PyQt5.QtGui import QFont
from PyQt5.QtWidgets import (
    QApplication, QHBoxLayout, QLabel, QMessageBox,
    QPushButton, QScrollArea, QVBoxLayout, QWidget,
)

from src.clipboard_store import save_clipboard_history

# ── 颜色系统（与 status_panel / knowledge_hub 统一）──────────────
BG   = "#fdf6f0"
CARD = "#fff8f3"
BD   = "#e8d8cc"
BD2  = "#d4c4b8"
T1   = "#5a4035"
T2   = "#8a7060"
T3   = "#c4a898"
ACC  = "#c4784a"

_ui_scale = 1.0


def _s(px):
    return max(1, round(px * _ui_scale))


def _fs(pt):
    return max(7, round(pt * _ui_scale))


class ClipboardWindow(QWidget):
    _BASE_W, _BASE_H = 440, 560
    _DESIGN_H = 1440

    def __init__(self, items: list[dict], parent=None):
        super().__init__(parent)
        self._items = items  # 共享 PetWindow._clipboard_items 引用
        self.setWindowFlags(Qt.WindowStaysOnTopHint | Qt.Tool | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)

        scr = QApplication.primaryScreen()
        logical_h = scr.geometry().height() if scr else 1440
        avail_h = scr.availableGeometry().height() if scr else 1080
        global _ui_scale
        _ui_scale = min(1.0, logical_h / self._DESIGN_H)

        self.W = max(320, int(self._BASE_W * _ui_scale))
        self.H = max(380, int(self._BASE_H * _ui_scale))
        self.H = min(self.H, avail_h - 60)
        self.setFixedSize(self.W, self.H)

        self._dp = QPoint()
        self._dg = False
        scr_geo = scr.geometry() if scr else QApplication.primaryScreen().geometry()
        self.move((scr_geo.width() - self.W) // 2, (scr_geo.height() - self.H) // 2)
        self._build()

    # ── 拖拽 ─────────────────────────────────────────────────────
    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self._dg = True
            self._dp = e.globalPos() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, e):
        if self._dg and e.buttons() == Qt.LeftButton:
            self.move(e.globalPos() - self._dp)

    def mouseReleaseEvent(self, _):
        self._dg = False

    def paintEvent(self, _):
        pass

    def closeEvent(self, event):
        event.ignore()
        self.hide()

    # ── 构建 ─────────────────────────────────────────────────────
    def _build(self):
        root = QWidget(self)
        root.setGeometry(0, 0, self.W, self.H)
        root.setObjectName("CB")
        root.setStyleSheet(
            f"QWidget#CB{{background:{BG};border-radius:{_s(22)}px;"
            f"border:1.5px solid {BD};}}")
        ml = QVBoxLayout(root)
        ml.setContentsMargins(_s(3), 0, _s(3), 0)
        ml.setSpacing(0)

        # 标题栏
        self._build_titlebar(ml)

        # 滚动列表
        self._build_list(ml)

        # 底部栏
        self._build_bottombar(ml)

        # 首次渲染
        self._render_items()

    def _build_titlebar(self, ml):
        tb = QWidget()
        tb.setFixedHeight(_s(48))
        tb.setStyleSheet(f"background:transparent;border-bottom:1px solid {BD};")
        lay = QHBoxLayout(tb)
        lay.setContentsMargins(_s(16), 0, _s(12), 0)
        lay.setSpacing(_s(8))

        lay.addWidget(QLabel("📋"))
        label = QLabel("剪贴板")
        label.setFont(QFont("Microsoft YaHei", _fs(14), QFont.Bold))
        label.setStyleSheet(f"color:{T1};background:transparent;border:none;")
        lay.addWidget(label)
        lay.addStretch()

        # 关闭按钮
        cb = QPushButton("✕")
        cb.setFixedSize(_s(30), _s(30))
        cb.setFont(QFont("Microsoft YaHei", _fs(12)))
        cb.setCursor(Qt.PointingHandCursor)
        cb.setStyleSheet(
            f"QPushButton{{background:transparent;color:{T3};border:none;"
            f"border-radius:{_s(15)}px;font-size:{_fs(14)}px;}}"
            f"QPushButton:hover{{background:#f0e8e0;color:{T2};}}")
        cb.clicked.connect(self.hide)
        lay.addWidget(cb)

        ml.addWidget(tb)

    def _build_list(self, ml):
        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._scroll.setStyleSheet(
            f"QScrollArea{{background:transparent;border:none;}}"
            f"QScrollBar:vertical{{width:{_s(6)}px;background:transparent;"
            f"border:none;margin:{_s(2)}px;}}"
            f"QScrollBar::handle:vertical{{background:#d4c4b8;"
            f"border-radius:{_s(3)}px;min-height:{_s(30)}px;}}"
            f"QScrollBar::handle:vertical:hover{{background:#c4a898;}}"
            f"QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical{{height:0;}}"
            f"QScrollBar::add-page:vertical,QScrollBar::sub-page:vertical{{background:transparent;}}")

        self._list_container = QWidget()
        self._list_container.setStyleSheet("background:transparent;border:none;")
        self._list_layout = QVBoxLayout(self._list_container)
        self._list_layout.setContentsMargins(_s(8), _s(8), _s(8), _s(8))
        self._list_layout.setSpacing(_s(6))
        self._list_layout.addStretch()

        self._scroll.setWidget(self._list_container)
        ml.addWidget(self._scroll, 1)

    def _build_bottombar(self, ml):
        bb = QWidget()
        bb.setFixedHeight(_s(44))
        bb.setStyleSheet(f"background:transparent;border-top:1px solid {BD};")
        lay = QHBoxLayout(bb)
        lay.setContentsMargins(_s(16), 0, _s(12), 0)
        lay.setSpacing(_s(8))

        self._count_label = QLabel()
        self._count_label.setFont(QFont("Microsoft YaHei", _fs(10)))
        self._count_label.setStyleSheet(f"color:{T3};background:transparent;border:none;")
        lay.addWidget(self._count_label)
        lay.addStretch()

        clear_btn = QPushButton("清除全部")
        clear_btn.setFont(QFont("Microsoft YaHei", _fs(10)))
        clear_btn.setCursor(Qt.PointingHandCursor)
        clear_btn.setFixedHeight(_s(28))
        clear_btn.setStyleSheet(
            f"QPushButton{{background:transparent;color:{T3};border:1px solid {BD};"
            f"border-radius:{_s(14)}px;padding:0 {_s(14)}px;}}"
            f"QPushButton:hover{{color:#c0392b;border-color:#c0392b;}}")
        clear_btn.clicked.connect(self._clear_all)
        lay.addWidget(clear_btn)

        ml.addWidget(bb)

    # ── 渲染 ─────────────────────────────────────────────────────
    def _render_items(self):
        """完全重建列表。"""
        # 清除旧卡片
        while self._list_layout.count() > 1:
            item = self._list_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        # 排序：置顶在前（ts 倒序），非置顶在后（ts 倒序）
        pinned = sorted(
            [i for i in self._items if i.get("pinned")],
            key=lambda x: x.get("ts", 0), reverse=True)
        unpinned = sorted(
            [i for i in self._items if not i.get("pinned")],
            key=lambda x: x.get("ts", 0), reverse=True)
        sorted_items = pinned + unpinned

        for item in sorted_items:
            card = self._make_card(item)
            self._list_layout.insertWidget(self._list_layout.count() - 1, card)

        self._count_label.setText(f"共 {len(self._items)} 条")

        # 无数据提示
        if not sorted_items:
            hint = QLabel("剪贴板为空，复制文本后将自动出现在这里")
            hint.setFont(QFont("Microsoft YaHei", _fs(10)))
            hint.setStyleSheet(f"color:{T3};background:transparent;border:none;padding:{_s(20)}px;")
            hint.setAlignment(Qt.AlignCenter)
            self._list_layout.insertWidget(self._list_layout.count() - 1, hint)

    def _make_card(self, item: dict) -> QWidget:
        """构建单条剪贴板卡片。"""
        card = QWidget()
        card.setCursor(Qt.PointingHandCursor)
        card.setStyleSheet(
            f"QWidget#clip_card{{background:{CARD};border:1.5px solid {BD};"
            f"border-radius:{_s(10)}px;}}"
            f"QWidget#clip_card:hover{{border-color:{BD2};}}")
        card.setObjectName("clip_card")
        card.mousePressEvent = lambda e: self._copy_to_clipboard(item) if e.button() == Qt.LeftButton else None

        lay = QVBoxLayout(card)
        lay.setContentsMargins(_s(12), _s(8), _s(12), _s(8))
        lay.setSpacing(_s(4))

        # 第一行：置顶标记 + 文本预览
        top_row = QHBoxLayout()
        top_row.setSpacing(_s(6))

        if item.get("pinned"):
            pin_icon = QLabel("📌")
            pin_icon.setFont(QFont("Microsoft YaHei", _fs(10)))
            pin_icon.setStyleSheet("background:transparent;border:none;")
            pin_icon.setFixedWidth(_s(20))

        # 文本预览
        text = item.get("text", "")
        preview = text[:80].replace("\n", " ").replace("\r", "")
        if len(text) > 80:
            preview += "…"

        text_lbl = QLabel(preview)
        text_lbl.setFont(QFont("Microsoft YaHei", _fs(10)))
        text_lbl.setStyleSheet(f"color:{T1};background:transparent;border:none;")
        text_lbl.setWordWrap(True)

        if item.get("pinned"):
            top_row.addWidget(pin_icon)
        top_row.addWidget(text_lbl, 1)
        lay.addLayout(top_row)

        # 第二行：时间 + 操作按钮
        bot_row = QHBoxLayout()
        bot_row.setSpacing(_s(8))

        ts_str = self._time_str(item.get("ts", 0))
        ts_lbl = QLabel(ts_str)
        ts_lbl.setFont(QFont("Microsoft YaHei", _fs(9)))
        ts_lbl.setStyleSheet(f"color:{T3};background:transparent;border:none;")
        bot_row.addWidget(ts_lbl)
        bot_row.addStretch()

        # 置顶/取消置顶
        pin_text = "已置顶" if item.get("pinned") else "置顶"
        pin_btn = QPushButton(pin_text)
        pin_btn.setFont(QFont("Microsoft YaHei", _fs(9)))
        pin_btn.setCursor(Qt.PointingHandCursor)
        pin_btn.setFixedHeight(_s(22))
        pin_btn.setStyleSheet(
            f"QPushButton{{background:transparent;color:{T3};border:1px solid {BD};"
            f"border-radius:{_s(11)}px;padding:0 {_s(10)}px;}}"
            f"QPushButton:hover{{color:{ACC};border-color:{ACC};}}")
        pin_btn.clicked.connect(lambda _, iid=item["id"]: self._pin_toggle(iid))
        bot_row.addWidget(pin_btn)

        # 删除
        del_btn = QPushButton("✕")
        del_btn.setFont(QFont("Microsoft YaHei", _fs(9)))
        del_btn.setCursor(Qt.PointingHandCursor)
        del_btn.setFixedSize(_s(22), _s(22))
        del_btn.setStyleSheet(
            f"QPushButton{{background:transparent;color:{T3};border:none;"
            f"border-radius:{_s(11)}px;font-size:{_fs(11)}px;}}"
            f"QPushButton:hover{{color:#c0392b;}}")
        del_btn.clicked.connect(lambda _, iid=item["id"]: self._delete_item(iid))
        bot_row.addWidget(del_btn)

        lay.addLayout(bot_row)
        return card

    # ── 操作 ─────────────────────────────────────────────────────
    def _copy_to_clipboard(self, item: dict):
        """复制全文到系统剪贴板并给出视觉反馈。"""
        text = item.get("text", "")
        if not text:
            return
        clipboard = QApplication.clipboard()
        clipboard.setText(text)

        # 视觉反馈：找到所有卡片，高亮当前匹配的
        for i in range(self._list_layout.count()):
            w = self._list_layout.itemAt(i).widget()
            if w and w.objectName() == "clip_card":
                # 检查是否为当前 item 的卡片
                w.setStyleSheet(
                    f"QWidget#clip_card{{background:{CARD};"
                    f"border:2px solid {ACC};border-radius:{_s(10)}px;}}")

    def _pin_toggle(self, item_id: str):
        """切换置顶状态。"""
        for item in self._items:
            if item["id"] == item_id:
                item["pinned"] = not item.get("pinned", False)
                item["ts"] = time.time()
                break
        save_clipboard_history(self._items)
        self._render_items()

    def _delete_item(self, item_id: str):
        """删除单条。"""
        self._items[:] = [i for i in self._items if i["id"] != item_id]
        save_clipboard_history(self._items)
        self._render_items()

    def _clear_all(self):
        """清除全部（确认后）。"""
        if not self._items:
            return
        reply = QMessageBox.question(
            self, "确认清除",
            f"确定要清除全部 {len(self._items)} 条剪贴板记录吗？",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if reply == QMessageBox.Yes:
            self._items.clear()
            save_clipboard_history(self._items)
            self._render_items()

    # ── 工具 ─────────────────────────────────────────────────────
    @staticmethod
    def _time_str(ts: float) -> str:
        """时间格式化：今天显示 HH:MM，否则显示 MM-DD HH:MM。"""
        if not ts:
            return ""
        try:
            dt = datetime.fromtimestamp(ts)
            now = datetime.now()
            if dt.date() == now.date():
                return dt.strftime("%H:%M")
            return dt.strftime("%m-%d %H:%M")
        except Exception:
            return ""
