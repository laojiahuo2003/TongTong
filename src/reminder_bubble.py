"""到点提醒气泡 —— 持久、可点击关闭、可堆叠。
区别于聊天气泡(bubble_widget):不自动淡出、可接收点击、支持堆叠。
由"提醒到点"与"快捷倒计时到 0"共用。配色取自 status_panel token。

UI 升级:多层柔光阴影 + 垂直渐变背景 + 弹出/淡出动画。
"""
from PyQt5.QtWidgets import QWidget, QApplication
from PyQt5.QtCore import Qt, QRectF, QRect, pyqtSignal
from PyQt5.QtGui import (QPainter, QColor, QFont, QFontMetrics,
                         QPainterPath, QBrush, QPen)
from src.status_panel import CARD, TB, T1, T2
from src.popup_utils import (draw_shadow, draw_card, PopupAnimationMixin,
                              shadow_margin_for_scale)

_DESIGN_H = 1440


class ReminderBubble(QWidget, PopupAnimationMixin):
    closed = pyqtSignal(object)   # 发出自身,供管理器回收

    def __init__(self, text: str, parent=None):
        super().__init__(parent)
        # 不加 WindowTransparentForInput → 可点击
        self.setWindowFlags(
            Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
        )
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_DeleteOnClose)  # 关闭时自动销毁
        self.setCursor(Qt.PointingHandCursor)
        scr = QApplication.primaryScreen()
        self._scale = min(1.0, scr.geometry().height() / _DESIGN_H) if scr else 1.0
        self._fs_main = max(8, round(11 * self._scale))
        self._fs_hint = max(7, round(8 * self._scale))
        self._max_w = max(100, round(360 * self._scale))  # 气泡最大宽度
        self._shadow_m = shadow_margin_for_scale(self._scale)
        self._text = text
        self._hint = "点击关闭"
        self._build_size()

        # 动画 Mixin 初始化
        self._anim_init()

    def _build_size(self):
        fmain = QFont("Microsoft YaHei", self._fs_main, QFont.Bold)
        fhint = QFont("Microsoft YaHei", self._fs_hint)
        padding = round(34 * self._scale)
        inner_w = self._max_w - padding
        # 用 boundingRect + TextWordWrap 计算换行后的尺寸
        main_rect = QFontMetrics(fmain).boundingRect(
            QRect(0, 0, inner_w, 0),
            Qt.TextWordWrap | Qt.AlignCenter,
            "⏰ " + self._text)
        hint_rect = QFontMetrics(fhint).boundingRect(
            QRect(0, 0, inner_w, 0),
            Qt.TextWordWrap | Qt.AlignCenter,
            self._hint)
        tw = max(main_rect.width(), hint_rect.width()) + padding
        th = (main_rect.height() + hint_rect.height()
              + round(24 * self._scale))
        # 加阴影边距
        self.setFixedSize(max(tw, round(100 * self._scale)) + self._shadow_m * 2,
                          th + self._shadow_m * 2)

    def show(self):
        """带弹出动画显示。"""
        self._anim_show()

    def hide(self):
        self._anim_stop_all()
        super().hide()

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.closed.emit(self)
            self._anim_fade_out(callback=lambda: QWidget.close(self))

    def paintEvent(self, _):
        if not self._visible or not self._text:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setOpacity(self.opacity)

        m = self._shadow_m
        r = QRectF(m, m, self.width() - 2 * m, self.height() - 2 * m)
        rad = round(14 * self._scale)

        # 弹出缩放变换
        if self._pop_scale < 1.0:
            cx = self.width() / 2.0
            cy = self.height() / 2.0
            p.translate(cx, cy)
            p.scale(self._pop_scale, self._pop_scale)
            p.translate(-cx, -cy)

        # 阴影 + 卡片
        draw_shadow(p, r, rad, self._scale)
        draw_card(p, r, rad, self._scale)

        # 主行:⏰ 事件（支持换行）
        fmain = QFont("Microsoft YaHei", self._fs_main, QFont.Bold)
        p.setPen(QColor(T1))
        p.setFont(fmain)
        hm = QFontMetrics(fmain).boundingRect(
            QRect(0, 0, int(r.width()) - round(20 * self._scale), 0),
            Qt.TextWordWrap | Qt.AlignCenter,
            "⏰ " + self._text).height()
        top = QRectF(r.x(), r.y() + round(7 * self._scale),
                     r.width(), hm)
        p.drawText(top.toRect(), Qt.TextWordWrap | Qt.AlignCenter, "⏰ " + self._text)

        # 次行:点击关闭
        fhint = QFont("Microsoft YaHei", self._fs_hint)
        p.setPen(QColor(T2))
        p.setFont(fhint)
        hh = QFontMetrics(fhint).height()
        bot = QRectF(r.x(), r.bottom() - round(7 * self._scale) - hh,
                     r.width(), hh)
        p.drawText(bot.toRect(), Qt.AlignCenter, self._hint)


class ReminderBubbleManager:
    """管理多个到点气泡:桌宠上方往上堆叠。位置由 main 每帧调 reposition 更新。"""
    def __init__(self):
        self._bubbles = []

    def show_bubble(self, text: str) -> ReminderBubble:
        b = ReminderBubble(text)
        b.closed.connect(self._on_closed)
        self._bubbles.append(b)
        b.show()
        return b

    def _on_closed(self, b):
        if b in self._bubbles:
            self._bubbles.remove(b)

    def active_bubbles(self):
        """返回当前所有未关闭的到点气泡(位置由 main 统一堆叠)。"""
        return list(self._bubbles)
