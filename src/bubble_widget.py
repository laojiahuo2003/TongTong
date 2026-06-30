"""
对话气泡组件 — 带弹出动画、平滑跟随、尾部三角、阴影和渐变背景。

视觉效果:
  - 弹出动画: 从 pet 中心放大弹出 (0.3 → 1.06 → 1.0)，带弹性回弹
  - 平滑跟随: 气泡跟随 pet 移动时做 200ms ease-out 插值
  - 尾部三角: 气泡底部三角箭头指向 pet，具备真正的"对话气泡"形态
  - 柔光阴影: 多层半透明偏移绘制，模拟投影深度
  - 渐变背景: 上亮下暗的垂直渐变，模拟光照
  - 淡出动画: cubic ease-out 曲线，比线性淡出更自然
  - 配色: 按 mood 切换柔和现代的配色方案
"""
from PyQt5.QtWidgets import QWidget, QApplication
from PyQt5.QtCore import Qt, QTimer, QRectF, QPointF
from PyQt5.QtGui import (
    QPainter, QColor, QFont, QFontMetrics, QPainterPath,
    QBrush, QPen, QTextDocument, QLinearGradient,
)

_DESIGN_H = 1440

# ── 配色方案（按 mood）─────────────────────────────────────────
# 每个 mood 对应 (背景顶色, 背景底色, 边框色, 文字色)
_MOOD_PALETTE = {
    "happy": (
        QColor(255, 250, 235, 245),   # 暖黄顶
        QColor(255, 240, 210, 245),   # 暖黄底
        QColor(240, 185, 90),         # 金色边框
        QColor(85, 55, 25),           # 深棕文字
    ),
    "sad": (
        QColor(238, 244, 255, 245),   # 浅蓝顶
        QColor(225, 235, 252, 245),   # 浅蓝底
        QColor(155, 180, 220),        # 灰蓝边框
        QColor(55, 60, 90),           # 深蓝灰文字
    ),
    "hungry": (
        QColor(255, 245, 235, 245),   # 暖桃顶
        QColor(255, 235, 218, 245),   # 暖桃底
        QColor(235, 155, 95),         # 珊瑚边框
        QColor(85, 50, 30),           # 深棕文字
    ),
    "sleep": (
        QColor(245, 243, 255, 240),   # 薰衣草顶
        QColor(236, 234, 250, 240),   # 薰衣草底
        QColor(175, 170, 210),        # 淡紫边框
        QColor(60, 55, 85),           # 深紫灰文字
    ),
    "default": (
        QColor(253, 253, 255, 243),   # 白顶
        QColor(240, 242, 250, 243),   # 浅灰蓝底
        QColor(195, 205, 225),        # 灰蓝边框
        QColor(48, 48, 68),           # 深灰文字
    ),
}


def _pick_palette(mood) -> tuple[QColor, QColor, QColor, QColor]:
    """根据 mood 返回 (bg_top, bg_bottom, border, text) 四个颜色。"""
    if mood is None:
        return _MOOD_PALETTE["default"]
    m = getattr(mood, "name", None) or str(mood)
    m = m.lower()
    for key in ("happy", "sad", "hungry", "sleep"):
        if key in m:
            return _MOOD_PALETTE[key]
    return _MOOD_PALETTE["default"]


class BubbleWidget(QWidget):
    """桌面宠物对话气泡。"""

    # 布局常量
    _PAD_H = 36          # 左右内边距
    _PAD_V = 32          # 上下内边距
    _RADIUS = 16         # 圆角半径
    _TAIL_H = 10         # 尾部三角高度
    _TAIL_W = 18         # 尾部三角宽度
    _SHADOW_OFFSET = 3   # 阴影 Y 偏移
    _SHADOW_LAYERS = 4   # 阴影层数
    _SHADOW_ALPHA = 22   # 单层阴影透明度

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowFlags(
            Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint |
            Qt.Tool | Qt.WindowTransparentForInput
        )
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)

        self.text = ""
        self.opacity = 1.0
        self._visible = False
        self.mood = None

        # ── 弹出动画状态 ──
        self._pop_scale = 0.3        # 当前缩放比
        self._pop_progress = 0.0     # 0→1
        self._pop_timer = QTimer(self)
        self._pop_timer.timeout.connect(self._pop_step)

        # ── 平滑移动动画 ──
        self._move_from = QPointF(0, 0)
        self._move_to = QPointF(0, 0)
        self._move_progress = 1.0    # 1.0 = 已完成
        self._move_timer = QTimer(self)
        self._move_timer.timeout.connect(self._move_step)

        # ── 自动隐藏 ──
        self.hide_timer = QTimer(self)
        self.hide_timer.timeout.connect(self._start_fade)

        # ── 淡出动画 ──
        self._fade_progress = 0.0
        self.fade_timer = QTimer(self)
        self.fade_timer.timeout.connect(self._fade_step)

        # 字号 & 最大宽度（按屏幕缩放）
        scr = QApplication.primaryScreen()
        _scale = min(1.0, scr.geometry().height() / _DESIGN_H) if scr else 1.0
        self._font_sz = max(7, round(10 * _scale))
        self._max_body_w = max(60, round(400 * _scale))
        self._max_text_w = self._max_body_w - self._PAD_H

    # ── 公开接口 ────────────────────────────────────────────────

    def show_message(self, text: str, duration: int = 3000, mood=None):
        """显示气泡消息。"""
        self.text = text
        self.mood = mood
        self.opacity = 1.0
        self._visible = True

        # 停止所有动画
        self.hide_timer.stop()
        self.fade_timer.stop()
        self._pop_timer.stop()
        self._fade_progress = 0.0

        # 计算尺寸
        self._recalc_size()
        self.show()

        # 启动弹出动画
        self._pop_scale = 0.3
        self._pop_progress = 0.0
        self._pop_timer.start(12)  # ~80fps

        self.update()

        # 设置自动隐藏
        self.hide_timer.start(duration)

    def smooth_move(self, x: int, y: int):
        """平滑移动到目标位置（ease-out cubic, ~200ms）。

        用于 _restack_above_pet 等外部布局代码替代直接 move()，
        让气泡跟随 pet 移动时视觉上更流畅。
        """
        if not self.isVisible():
            super().move(x, y)
            return

        dx = x - self.x()
        dy = y - self.y()
        dist_sq = dx * dx + dy * dy

        if dist_sq < 16:          # < 4px, 无需动画
            super().move(x, y)
            return
        if dist_sq > 40000:       # > 200px, 跨屏跳跃直接到位
            super().move(x, y)
            return

        # 如果上一次移动动画还没结束，从当前位置开始
        if self._move_timer.isActive():
            self._move_timer.stop()
            self._move_from = QPointF(self.x(), self.y())
        else:
            self._move_from = QPointF(self.x(), self.y())

        self._move_to = QPointF(x, y)
        self._move_progress = 0.0
        self._move_timer.start(12)

    # ── 动画步骤 ────────────────────────────────────────────────

    def _pop_step(self):
        """弹出动画步进 — 弹簧缓动曲线。"""
        self._pop_progress += 0.042  # ~24 帧完成

        t = self._pop_progress
        if t >= 1.0:
            self._pop_scale = 1.0
            self._pop_timer.stop()
        elif t < 0.65:
            # 放大阶段: 0.3 → 1.06
            self._pop_scale = 0.3 + 0.76 * (t / 0.65)
        else:
            # 回弹阶段: 1.06 → 1.0（衰减振荡）
            decay = (t - 0.65) / 0.35
            self._pop_scale = 1.0 + 0.06 * (1.0 - decay) * (1.0 - decay)

        self.update()

    def _move_step(self):
        """平滑移动步进 — ease-out cubic。"""
        self._move_progress += 0.075

        if self._move_progress >= 1.0:
            self._move_progress = 1.0
            self._move_timer.stop()
            x = int(self._move_to.x())
            y = int(self._move_to.y())
        else:
            t = self._move_progress
            # ease-out cubic: 1 - (1-t)^3
            eased = 1.0 - (1.0 - t) * (1.0 - t) * (1.0 - t)
            x = int(self._move_from.x() + (self._move_to.x() - self._move_from.x()) * eased)
            y = int(self._move_from.y() + (self._move_to.y() - self._move_from.y()) * eased)

        super().move(x, y)

    def _start_fade(self):
        """开始淡出。"""
        self.hide_timer.stop()
        self._fade_progress = 0.0
        self.fade_timer.start(14)  # ~70fps

    def _fade_step(self):
        """淡出步进 — cubic ease-out 曲线。"""
        self._fade_progress += 0.038

        if self._fade_progress >= 1.0:
            self.opacity = 0.0
            self._visible = False
            self.fade_timer.stop()
            self.hide()
            self.update()
            return

        # ease-out cubic: 从 1 平滑降到 0
        t = self._fade_progress
        eased = 1.0 - (1.0 - t) * (1.0 - t) * (1.0 - t)
        self.opacity = 1.0 - eased
        self.update()

    # ── 尺寸计算 ────────────────────────────────────────────────

    def _recalc_size(self):
        """根据文本内容重新计算气泡尺寸。"""
        font = QFont("Microsoft YaHei", self._font_sz)
        doc = QTextDocument()
        doc.setDefaultFont(font)
        doc.setPlainText(self.text)
        doc.setTextWidth(self._max_text_w)
        doc_size = doc.documentLayout().documentSize()

        body_w = min(int(doc_size.width()) + self._PAD_H, self._max_body_w)
        body_h = max(int(doc_size.height()) + self._PAD_V,
                     QFontMetrics(font).height() + 24)

        # 总宽高 = 气泡体 + 阴影空间 + 尾部空间
        total_w = body_w + self._SHADOW_OFFSET + self._SHADOW_LAYERS * 2 + 4
        total_h = body_h + self._TAIL_H + self._SHADOW_OFFSET + self._SHADOW_LAYERS * 2 + 4

        self.setFixedSize(max(total_w, 80), max(total_h, 50))
        self._body_w = body_w
        self._body_h = body_h

    # ── 绘制 ────────────────────────────────────────────────────

    def paintEvent(self, event):
        if not self._visible or not self.text:
            return

        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)

        # ── 应用淡出透明度 ──
        p.setOpacity(self.opacity)

        # ── 获取配色 ──
        bg_top, bg_bot, border_c, text_c = _pick_palette(self.mood)

        # ── 计算气泡体矩形（为阴影和尾部留空间）──
        margin = self._SHADOW_OFFSET + self._SHADOW_LAYERS + 2
        body_rect = QRectF(
            margin,
            margin,
            self._body_w,
            self._body_h,
        )

        # ── 应用弹出缩放变换 ──
        if self._pop_scale < 1.0:
            cx = self.width() / 2.0
            cy = (body_rect.bottom() + self._TAIL_H) / 2.0
            p.translate(cx, cy)
            p.scale(self._pop_scale, self._pop_scale)
            p.translate(-cx, -cy)

        # ── 1. 绘制阴影（多层偏移半透明叠加，模拟柔光投影）──
        for i in range(self._SHADOW_LAYERS):
            offset = self._SHADOW_OFFSET + i * 1.8
            alpha = self._SHADOW_ALPHA - i * 4
            shadow_rect = body_rect.translated(0, offset)
            shadow_path = QPainterPath()
            shadow_path.addRoundedRect(shadow_rect, self._RADIUS, self._RADIUS)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(0, 0, 0, max(alpha, 4)))
            p.drawPath(shadow_path)

        # ── 2. 绘制气泡主体（垂直渐变）──
        body_path = QPainterPath()
        body_path.addRoundedRect(body_rect, self._RADIUS, self._RADIUS)

        gradient = QLinearGradient(body_rect.topLeft(), body_rect.bottomLeft())
        gradient.setColorAt(0.0, bg_top)
        gradient.setColorAt(0.35, bg_top)
        gradient.setColorAt(1.0, bg_bot)
        p.setBrush(QBrush(gradient))
        p.setPen(QPen(border_c, 2.0))
        p.drawPath(body_path)

        # ── 3. 高光线（顶部细弧线，增加质感）──
        highlight_path = QPainterPath()
        hr = body_rect.adjusted(8, 3, -8, 0)
        highlight_path.addRoundedRect(hr, self._RADIUS - 3, self._RADIUS - 3)
        p.setPen(QPen(QColor(255, 255, 255, 50), 1.0))
        p.setBrush(Qt.NoBrush)
        p.drawPath(highlight_path)

        # ── 4. 绘制尾部三角（指向 pet）──
        tail_cx = body_rect.center().x()
        tail_top = body_rect.bottom() - 1  # 与主体底部无缝衔接

        tail_path = QPainterPath()
        tail_path.moveTo(tail_cx - self._TAIL_W / 2, tail_top)
        tail_path.lineTo(tail_cx, tail_top + self._TAIL_H)
        tail_path.lineTo(tail_cx + self._TAIL_W / 2, tail_top)
        tail_path.closeSubpath()

        # 尾部填充使用渐变底部颜色
        p.setBrush(QBrush(bg_bot))
        p.setPen(QPen(border_c, 2.0))
        # 去掉尾部顶边（与主体重合的那条边）的边框
        p.drawPath(tail_path)

        # ── 5. 绘制文字 ──
        text_rect = body_rect.adjusted(14, 12, -14, -12)
        p.setPen(text_c)
        p.setFont(QFont("Microsoft YaHei", self._font_sz))
        p.drawText(text_rect, Qt.TextWordWrap | Qt.AlignCenter, self.text)

    # ── 清理 ────────────────────────────────────────────────────

    def hide(self):
        """隐藏时停止所有动画定时器。"""
        self._pop_timer.stop()
        self._move_timer.stop()
        self.hide_timer.stop()
        self.fade_timer.stop()
        super().hide()
