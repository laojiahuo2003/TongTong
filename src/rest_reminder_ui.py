"""休息提醒 UI 组件 — RestReminderBubble(可点击提醒气泡) + GuidedRestOverlay(休息浮窗)。

设计遵循现有模式:
  - ReminderBubble 的 frameless + stay-on-top + 自定义 paintEvent 模式
  - status_panel 的设计令牌 (CARD, TB, T1, T2, ACC)
  - _DESIGN_H=1440 DPI 缩放

UI 升级:多层柔光阴影 + 垂直渐变背景 + 弹出/淡出动画 + 按钮美化。
"""
from PyQt5.QtWidgets import QWidget, QApplication
from PyQt5.QtCore import Qt, QRectF, QRect, pyqtSignal, QTimer
from PyQt5.QtGui import (QPainter, QColor, QFont, QFontMetrics,
                         QPainterPath, QBrush, QPen)

from src.status_panel import CARD, TB, T1, T2, BD
from src.timer_core import format_remaining
from src.popup_utils import (draw_shadow, draw_card, draw_button,
                              PopupAnimationMixin, shadow_margin_for_scale)

_DESIGN_H = 1440


# ── 提醒气泡 ────────────────────────────────────────────────────────
class RestReminderBubble(QWidget, PopupAnimationMixin):
    """休息提醒气泡,有两个按钮:'开始休息'和'稍后再说'。
    30 秒无操作自动消失。"""

    rest_accepted = pyqtSignal()   # 用户点了"开始休息"
    snoozed = pyqtSignal()         # 用户点了"稍后再说"
    dismissed = pyqtSignal()       # 自动消失

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowFlags(
            Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
        )
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_DeleteOnClose)  # 关闭时自动销毁，防止内存泄漏
        self.setCursor(Qt.PointingHandCursor)

        scr = QApplication.primaryScreen()
        self._scale = min(1.0, scr.geometry().height() / _DESIGN_H) if scr else 1.0
        self._shadow_m = shadow_margin_for_scale(self._scale)

        self._fs_title = max(9, round(12 * self._scale))
        self._fs_sub = max(7, round(9 * self._scale))
        self._fs_btn = max(8, round(11 * self._scale))

        # 按钮命中区域(在 paintEvent 中更新,在 mousePressEvent 中使用)
        self._accept_rect = QRectF()
        self._snooze_rect = QRectF()

        self._build_size()

        # 30 秒自动消失
        self._auto_dismiss = QTimer(self, singleShot=True, interval=30000)
        self._auto_dismiss.timeout.connect(self._on_auto_dismiss)

        # 动画 Mixin 初始化
        self._anim_init()

    def _build_size(self):
        ft = QFont("Microsoft YaHei", self._fs_title, QFont.Bold)
        fs = QFont("Microsoft YaHei", self._fs_sub)
        fb = QFont("Microsoft YaHei", self._fs_btn, QFont.Bold)

        tw = QFontMetrics(ft).horizontalAdvance("到你该休息一下啦!")
        sw = QFontMetrics(fs).horizontalAdvance("已连续工作 45 分钟")
        bw = max(
            QFontMetrics(fb).horizontalAdvance("开始休息"),
            QFontMetrics(fb).horizontalAdvance("稍后再说"),
        )
        content_w = max(tw, sw, bw * 2 + round(20 * self._scale))
        w = content_w + round(48 * self._scale)

        h_title = QFontMetrics(ft).height()
        h_sub = QFontMetrics(fs).height()
        h_btn = QFontMetrics(fb).height() + round(18 * self._scale)
        h = (round(14 * self._scale) + h_title
             + round(6 * self._scale) + h_sub
             + round(16 * self._scale) + h_btn
             + round(14 * self._scale))

        self.setFixedSize(max(w, round(220 * self._scale)) + self._shadow_m * 2,
                          h + self._shadow_m * 2)

    def show(self):
        """带弹出动画显示。"""
        self._auto_dismiss.start()
        self._anim_show()

    def hide(self):
        self._anim_stop_all()
        self._auto_dismiss.stop()
        super().hide()

    def close(self):
        """外部调用 close():淡出后真正关闭。"""
        self._auto_dismiss.stop()
        if not self._visible:
            QWidget.close(self)
            return
        self._anim_fade_out(callback=lambda: QWidget.close(self))

    # ── 事件 ────────────────────────────────────────────────────────
    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            pos = e.pos()
            if self._accept_rect.contains(pos):
                self.rest_accepted.emit()
                self._auto_dismiss.stop()
                self._anim_fade_out(callback=lambda: QWidget.close(self))
                return
            if self._snooze_rect.contains(pos):
                self.snoozed.emit()
                self._auto_dismiss.stop()
                self._anim_fade_out(callback=lambda: QWidget.close(self))
                return
            self.dismissed.emit()
            self._auto_dismiss.stop()
            self._anim_fade_out(callback=lambda: QWidget.close(self))

    def _on_auto_dismiss(self):
        self.dismissed.emit()
        self._anim_fade_out(callback=lambda: QWidget.close(self))

    # ── 绘制 ────────────────────────────────────────────────────────
    def paintEvent(self, _):
        if not self._visible:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setOpacity(self.opacity)

        m = self._shadow_m
        r = QRectF(m, m, self.width() - 2 * m, self.height() - 2 * m)
        rad = round(16 * self._scale)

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

        pad_x = round(20 * self._scale)
        y = r.y() + round(12 * self._scale)

        # 标题
        ft = QFont("Microsoft YaHei", self._fs_title, QFont.Bold)
        p.setFont(ft)
        p.setPen(QColor(T1))
        fth = QFontMetrics(ft).height()
        title_rect = QRectF(r.x() + pad_x, y, r.width() - pad_x * 2, fth)
        p.drawText(title_rect.toRect(), Qt.AlignCenter, "到你该休息一下啦!")
        y += fth + round(6 * self._scale)

        # 副标题
        fs = QFont("Microsoft YaHei", self._fs_sub)
        p.setFont(fs)
        p.setPen(QColor(T2))
        fsh = QFontMetrics(fs).height()
        sub_rect = QRectF(r.x() + pad_x, y, r.width() - pad_x * 2, fsh)
        p.drawText(sub_rect.toRect(), Qt.AlignCenter, "起来活动一下,让眼睛和身体放松吧~")
        y += fsh + round(18 * self._scale)

        # ── 按钮行 ──
        fb = QFont("Microsoft YaHei", self._fs_btn, QFont.Bold)
        fbh = QFontMetrics(fb).height()
        btn_pad_v = round(9 * self._scale)
        btn_h = fbh + btn_pad_v * 2

        btn_spacing = round(16 * self._scale)
        accept_text = "开始休息"
        snooze_text = "稍后再说"
        accept_w = QFontMetrics(fb).horizontalAdvance(accept_text) + round(36 * self._scale)
        snooze_w = QFontMetrics(fb).horizontalAdvance(snooze_text) + round(36 * self._scale)
        total_btn_w = accept_w + snooze_w + btn_spacing
        btn_start_x = r.x() + (r.width() - total_btn_w) / 2.0
        btn_y = y

        # "开始休息" 按钮 — 绿色渐变
        accept_rect = QRectF(btn_start_x, btn_y, accept_w, btn_h)
        self._accept_rect = accept_rect
        draw_button(p, accept_rect, accept_text, "primary", fb, self._scale)

        # "稍后再说" 按钮 — 描边
        snooze_rect = QRectF(btn_start_x + accept_w + btn_spacing, btn_y, snooze_w, btn_h)
        self._snooze_rect = snooze_rect
        draw_button(p, snooze_rect, snooze_text, "secondary", fb, self._scale)


# ── 休息浮窗 ────────────────────────────────────────────────────────
class GuidedRestOverlay(QWidget, PopupAnimationMixin):
    """休息浮窗,显示倒计时 + 当前提示语 + 结束按钮。
    提示语在休息期间循环轮播,由外部 set_progress() 驱动更新。"""

    rest_cancelled = pyqtSignal()   # 用户点了"结束休息"

    def __init__(self, parent=None):
        super().__init__(parent)
        self._remaining = 0.0
        self._tip_text = ""

        self.setWindowFlags(
            Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
        )
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_DeleteOnClose)  # 关闭时自动销毁，防止内存泄漏
        self.setCursor(Qt.PointingHandCursor)

        scr = QApplication.primaryScreen()
        self._scale = min(1.0, scr.geometry().height() / _DESIGN_H) if scr else 1.0
        self._shadow_m = shadow_margin_for_scale(self._scale)

        self._fs_title = max(9, round(13 * self._scale))
        self._fs_tip = max(7, round(10 * self._scale))
        self._fs_time = max(14, round(28 * self._scale))
        self._fs_btn = max(7, round(10 * self._scale))

        self._end_rect = QRectF()

        self._build_size()

        # 动画 Mixin 初始化
        self._anim_init()

    def _build_size(self):
        ft = QFont("Microsoft YaHei", self._fs_title, QFont.Bold)
        ftip = QFont("Microsoft YaHei", self._fs_tip)
        ftime = QFont("Microsoft YaHei", self._fs_time, QFont.Bold)
        fbtn = QFont("Microsoft YaHei", self._fs_btn)

        # 宽度取标题和最宽提示语中的较大者
        tips = ["闭上眼睛，放松眼部肌肉", "向远处眺望，缓解眼疲劳",
                "转动脖子，放松颈椎", "站起来走动一下"]
        max_tip_w = max(QFontMetrics(ftip).horizontalAdvance(t) for t in tips)
        title_w = QFontMetrics(ft).horizontalAdvance("🧘 休息中")
        w = max(title_w, max_tip_w) + round(48 * self._scale)

        h = (round(16 * self._scale) + QFontMetrics(ft).height()
             + round(12 * self._scale) + QFontMetrics(ftip).height()
             + round(14 * self._scale) + QFontMetrics(ftime).height()
             + round(16 * self._scale) + QFontMetrics(fbtn).height() + round(14 * self._scale)
             + round(14 * self._scale))

        self.setFixedSize(max(w, round(260 * self._scale)) + self._shadow_m * 2,
                          h + self._shadow_m * 2)

    def set_progress(self, remaining_seconds: float, tip_text: str):
        """每帧调用,更新倒计时和提示语。"""
        self._remaining = remaining_seconds
        self._tip_text = tip_text
        self.update()

    def show(self):
        """带弹出动画显示。"""
        self._anim_show()

    def hide(self):
        self._anim_stop_all()
        super().hide()

    def close(self):
        """外部调用 close():淡出后真正关闭。"""
        if not self._visible:
            QWidget.close(self)
            return
        self._anim_fade_out(callback=lambda: QWidget.close(self))

    # ── 事件 ────────────────────────────────────────────────────────
    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            pos = e.pos()
            if self._end_rect.contains(pos):
                self.rest_cancelled.emit()
                self._anim_fade_out(callback=lambda: QWidget.close(self))

    # ── 绘制 ────────────────────────────────────────────────────────
    def paintEvent(self, _):
        if not self._visible:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setOpacity(self.opacity)

        m = self._shadow_m
        r = QRectF(m, m, self.width() - 2 * m, self.height() - 2 * m)
        rad = round(16 * self._scale)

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

        pad_x = round(20 * self._scale)
        y = r.y() + round(14 * self._scale)

        # 标题
        ft = QFont("Microsoft YaHei", self._fs_title, QFont.Bold)
        p.setFont(ft)
        p.setPen(QColor(T1))
        fth = QFontMetrics(ft).height()
        title_rect = QRectF(r.x() + pad_x, y, r.width() - pad_x * 2, fth)
        p.drawText(title_rect.toRect(), Qt.AlignCenter, "🧘 休息中")
        y += fth + round(14 * self._scale)

        # 提示语
        ftip = QFont("Microsoft YaHei", self._fs_tip)
        p.setFont(ftip)
        p.setPen(QColor(T1))
        ftiph = QFontMetrics(ftip).height()
        tip_rect = QRectF(r.x() + pad_x, y, r.width() - pad_x * 2, ftiph)
        p.drawText(tip_rect.toRect(), Qt.AlignCenter, self._tip_text)
        y += ftiph + round(16 * self._scale)

        # 倒计时
        ftime = QFont("Microsoft YaHei", self._fs_time, QFont.Bold)
        p.setFont(ftime)
        p.setPen(QColor(TB))
        ftimeh = QFontMetrics(ftime).height()
        time_rect = QRectF(r.x() + pad_x, y, r.width() - pad_x * 2, ftimeh)
        time_text = format_remaining(max(0, self._remaining))
        p.drawText(time_rect.toRect(), Qt.AlignCenter, time_text)
        y += ftimeh + round(18 * self._scale)

        # "结束休息" 按钮 — 柔和红色
        fbtn = QFont("Microsoft YaHei", self._fs_btn)
        fbh = QFontMetrics(fbtn).height()
        btn_pad_v = round(7 * self._scale)
        btn_h = fbh + btn_pad_v * 2
        end_text = "结束休息"
        end_w = QFontMetrics(fbtn).horizontalAdvance(end_text) + round(24 * self._scale)
        end_x = r.x() + (r.width() - end_w) / 2.0
        end_rect = QRectF(end_x, y, end_w, btn_h)
        self._end_rect = end_rect

        draw_button(p, end_rect, end_text, "danger", fbtn, self._scale)
