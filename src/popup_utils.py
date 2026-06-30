"""共享弹出窗口 UI 工具 — 阴影、渐变卡片、按钮绘制、弹出/淡出动画 Mixin。

复用自 BubbleWidget 的成熟方案:
  - 4 层柔光阴影 (多层偏移 + alpha 衰减)
  - QLinearGradient 垂直渐变背景
  - 弹性弹出动画 (0.3→1.06→1.0)
  - cubic ease-out 淡出动画
"""

from PyQt5.QtWidgets import QWidget
from PyQt5.QtCore import Qt, QTimer, QRectF
from PyQt5.QtGui import (
    QPainter, QColor, QFont, QPainterPath,
    QBrush, QPen, QLinearGradient,
)

from src.status_panel import CARD, TB, T2, BD

# ═══════════════════════════════════════════════════════════════
# 阴影常量
# ═══════════════════════════════════════════════════════════════

_SHADOW_LAYERS = 4
_SHADOW_ALPHA = 22              # 首层基础透明度
_SHADOW_ALPHA_DECAY = 4         # 每层透明度衰减
_SHADOW_OFFSET = 3              # 首层 Y 偏移 (逻辑像素,调用方应乘 scale)
_SHADOW_OFFSET_STEP = 1.8       # 每层额外偏移 (逻辑像素)
_SHADOW_MARGIN = (_SHADOW_OFFSET + _SHADOW_LAYERS * _SHADOW_OFFSET_STEP + 4)

# ═══════════════════════════════════════════════════════════════
# 动画常量
# ═══════════════════════════════════════════════════════════════

_POP_FRAME_MS = 12              # ~83fps
_POP_SPEED = 0.042              # 每帧进度 (~24 帧完成)
_FADE_FRAME_MS = 14             # ~70fps
_FADE_SPEED = 0.038             # 每帧进度

# ═══════════════════════════════════════════════════════════════
# 渐变默认色
# ═══════════════════════════════════════════════════════════════

_CARD_BOTTOM = "#f2e8db"        # CARD 的微暗版本,用于渐变底部


# ═══════════════════════════════════════════════════════════════
# 绘制函数
# ═══════════════════════════════════════════════════════════════

def draw_shadow(painter: QPainter, rect: QRectF, radius: float, scale: float = 1.0):
    """绘制多层柔光阴影。rect 为内容矩形(不含阴影边距)。"""
    for i in range(_SHADOW_LAYERS):
        offset = (_SHADOW_OFFSET + i * _SHADOW_OFFSET_STEP) * scale
        alpha = max(4, _SHADOW_ALPHA - i * _SHADOW_ALPHA_DECAY)
        shadow_rect = rect.translated(0, offset)
        shadow_path = QPainterPath()
        shadow_path.addRoundedRect(shadow_rect, radius, radius)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(0, 0, 0, alpha))
        painter.drawPath(shadow_path)


def draw_card(painter: QPainter, rect: QRectF, radius: float,
              scale: float = 1.0, border: bool = True,
              bg_top: QColor | None = None,
              bg_bottom: QColor | None = None,
              border_color: QColor | None = None):
    """绘制渐变圆角卡片背景。默认使用 CARD→#f2e8db 暖色渐变、TB 边框。"""
    if bg_top is None:
        bg_top = QColor(CARD)
    if bg_bottom is None:
        bg_bottom = QColor(_CARD_BOTTOM)
    if border_color is None:
        border_color = QColor(TB)

    body_path = QPainterPath()
    body_path.addRoundedRect(rect, radius, radius)

    gradient = QLinearGradient(rect.topLeft(), rect.bottomLeft())
    gradient.setColorAt(0.0, bg_top)
    gradient.setColorAt(0.35, bg_top)
    gradient.setColorAt(1.0, bg_bottom)
    painter.setBrush(QBrush(gradient))

    if border:
        painter.setPen(QPen(border_color, max(1.0, 2.0 * scale)))
    else:
        painter.setPen(Qt.NoPen)
    painter.drawPath(body_path)


def draw_button(painter: QPainter, rect: QRectF, text: str, style: str,
                font: QFont, scale: float = 1.0):
    """在 paintEvent 中手动绘制一个按钮。

    style:
      - "primary": 绿色渐变填充,白字
      - "secondary": 描边,灰色字
      - "danger": 柔和红填充,暗红字

    返回按钮矩形 (QRectF),供调用方做 hit-test。
    """
    rad = round(10 * scale)
    path = QPainterPath()
    path.addRoundedRect(rect, rad, rad)

    if style == "primary":
        grad = QLinearGradient(rect.topLeft(), rect.bottomLeft())
        grad.setColorAt(0.0, QColor("#6dc988"))
        grad.setColorAt(1.0, QColor("#4ca868"))
        painter.setBrush(QBrush(grad))
        painter.setPen(Qt.NoPen)
        painter.drawPath(path)
        painter.setPen(QColor("white"))
    elif style == "secondary":
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(QColor(BD), max(1.0, 1.5 * scale)))
        painter.drawPath(path)
        painter.setPen(QColor(T2))
    elif style == "danger":
        grad = QLinearGradient(rect.topLeft(), rect.bottomLeft())
        grad.setColorAt(0.0, QColor("#e8c8c0"))
        grad.setColorAt(1.0, QColor("#d4b0a8"))
        painter.setBrush(QBrush(grad))
        painter.setPen(Qt.NoPen)
        painter.drawPath(path)
        painter.setPen(QColor("#8a5050"))
    else:
        # fallback: secondary
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(QColor(BD), max(1.0, 1.5 * scale)))
        painter.drawPath(path)
        painter.setPen(QColor(T2))

    painter.setFont(font)
    painter.drawText(rect.toRect(), Qt.AlignCenter, text)
    return rect


# ═══════════════════════════════════════════════════════════════
# PopupAnimationMixin
# ═══════════════════════════════════════════════════════════════

class PopupAnimationMixin:
    """Mixin 提供弹出(pop-in scale)和淡出(fade-out cubic)动画。

    宿主 Widget 要求:
      - 必须是 QWidget 子类,且设置了 WA_TranslucentBackground
      - __init__ 末尾调用 self._anim_init()
      - 使用 self._anim_show() 替代 show()
      - 使用 self._anim_fade_out(callback) 替代直接 close()
      - 覆盖 hide() → 调用 self._anim_stop_all() 再 super().hide()
      - paintEvent 中应用 self.opacity 和 self._pop_scale
    """

    def _anim_init(self):
        """在 __init__ 末尾调用。"""
        self._pop_scale = 0.3
        self._pop_progress = 0.0
        self.opacity = 1.0
        self._visible = False

        self._pop_timer = QTimer(self)
        self._pop_timer.timeout.connect(self._pop_step)

        self._fade_progress = 0.0
        self._fade_timer = QTimer(self)
        self._fade_timer.timeout.connect(self._fade_step)

        self._fade_callback = None

    def _anim_show(self):
        """带弹出动画的 show()。"""
        self._pop_timer.stop()
        self._fade_timer.stop()
        self._pop_scale = 0.3
        self._pop_progress = 0.0
        self._fade_progress = 0.0
        self.opacity = 1.0
        self._visible = True
        # 调用 QWidget.show() (跳过本类或子类的覆盖)
        QWidget.show(self)
        self.raise_()
        self._pop_timer.start(_POP_FRAME_MS)
        self.update()

    def _anim_fade_out(self, callback=None):
        """开始淡出动画。完成后调用 callback 并隐藏 widget。"""
        self._fade_progress = 0.0
        self._fade_callback = callback
        self._pop_timer.stop()
        self._fade_timer.start(_FADE_FRAME_MS)

    def _pop_step(self):
        """弹出动画步进 — 弹性缓动: 0.3 → 1.06 → 1.0。"""
        self._pop_progress += _POP_SPEED
        t = self._pop_progress
        if t >= 1.0:
            self._pop_scale = 1.0
            self._pop_timer.stop()
        elif t < 0.65:
            self._pop_scale = 0.3 + 0.76 * (t / 0.65)
        else:
            decay = (t - 0.65) / 0.35
            self._pop_scale = 1.0 + 0.06 * (1.0 - decay) * (1.0 - decay)
        self.update()

    def _fade_step(self):
        """淡出步进 — cubic ease-out。"""
        self._fade_progress += _FADE_SPEED
        if self._fade_progress >= 1.0:
            self.opacity = 0.0
            self._visible = False
            self._fade_timer.stop()
            QWidget.hide(self)
            self.update()
            if self._fade_callback:
                cb = self._fade_callback
                self._fade_callback = None
                cb()
            return
        t = self._fade_progress
        eased = 1.0 - (1.0 - t) * (1.0 - t) * (1.0 - t)
        self.opacity = 1.0 - eased
        self.update()

    def _anim_stop_all(self):
        """停止所有动画计时器。应在 hide() 覆盖中调用。"""
        self._pop_timer.stop()
        self._fade_timer.stop()


def shadow_margin_for_scale(scale: float) -> int:
    """返回按 scale 缩放后的阴影边距(逻辑像素)。"""
    return max(4, round(_SHADOW_MARGIN * scale))
