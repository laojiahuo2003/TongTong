"""
单实例锁 — 阻止同一应用重复启动。

Windows: 使用命名 Mutex 检测已有实例，弹出友好提示对话框后退出。
其他平台: 无操作（允许直接启动）。
"""
from __future__ import annotations
import sys


def ensure_single_instance(mutex_name: str, app_display_name: str = "蓝色小嗵") -> None:
    """
    确保应用只启动一个实例。

    如果已有实例在运行，弹出提示对话框后退出进程。
    注意：Win32 Mutex 检测必须在 PyQt5 QApplication 创建之前调用。

    Args:
        mutex_name: 全局唯一的 Mutex 名称
        app_display_name: 弹窗中的应用显示名称
    """
    if sys.platform != "win32":
        return  # 非 Windows 平台暂不支持

    import ctypes
    _mutex = ctypes.windll.kernel32.CreateMutexW(None, False, mutex_name)
    if ctypes.windll.kernel32.GetLastError() != 183:  # ERROR_ALREADY_EXISTS
        return  # 首个实例，正常继续

    # 已有实例运行 → 弹窗提示后退出
    from PyQt5.QtWidgets import (
        QApplication, QDialog, QLabel, QPushButton,
        QVBoxLayout, QHBoxLayout, QFrame, QGraphicsDropShadowEffect,
    )
    from PyQt5.QtCore import Qt
    from PyQt5.QtGui import QFont, QPixmap, QColor

    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
    QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)
    app = QApplication(sys.argv)
    dlg = QDialog(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
    dlg.setAttribute(Qt.WA_TranslucentBackground)
    lay = QVBoxLayout(dlg)
    lay.setContentsMargins(16, 12, 16, 16)
    card = QFrame(); card.setObjectName("c")
    card.setStyleSheet(
        "QFrame#c{background:qlineargradient(x1:0,y1:0,x2:0,y2:1,"
        "stop:0 #f8faff,stop:1 #eef2fa);"
        "border-radius:16px;border:1px solid #d0d8e8}"
        "QLabel{background:transparent;border:none}")
    sh = QGraphicsDropShadowEffect()
    sh.setBlurRadius(24); sh.setColor(QColor(0,0,0,50)); sh.setOffset(0,4)
    card.setGraphicsEffect(sh)
    lay.addWidget(card)
    inner = QVBoxLayout(card)
    inner.setContentsMargins(28, 22, 28, 20); inner.setSpacing(10)
    row = QHBoxLayout()
    _base = (sys._MEIPASS if getattr(sys, "frozen", False)
             else os.path.dirname(os.path.abspath(__file__)))
    import os
    ico = QLabel()
    px = QPixmap(os.path.join(_base, "icons", "icon.png"))
    if not px.isNull():
        ico.setPixmap(px.scaled(36, 36, Qt.KeepAspectRatio, Qt.SmoothTransformation))
    ico.setFixedSize(40, 40)
    row.addWidget(ico)
    t = QLabel(app_display_name)
    t.setFont(QFont("Microsoft YaHei", 13, QFont.Bold))
    t.setStyleSheet("color:#3a4a6a;")
    row.addWidget(t); row.addStretch()
    inner.addLayout(row)
    m = QLabel("桌宠已经在运行中了哦~\n\n请检查系统托盘 \U0001f43e")
    m.setFont(QFont("Microsoft YaHei", 11))
    m.setStyleSheet("color:#5a6a8a;")
    m.setAlignment(Qt.AlignCenter)
    inner.addWidget(m)
    inner.addSpacing(6)
    btn = QPushButton("我知道了")
    btn.setFixedSize(110, 36)
    btn.setFont(QFont("Microsoft YaHei", 10))
    btn.setCursor(Qt.PointingHandCursor)
    btn.setStyleSheet(
        "QPushButton{background:qlineargradient(x1:0,y1:0,x2:0,y2:1,"
        "stop:0 #6a8fd8,stop:1 #5a7fc8);"
        "color:white;border-radius:10px;border:none}"
        "QPushButton:hover{background:qlineargradient(x1:0,y1:0,x2:0,y2:1,"
        "stop:0 #7a9fe8,stop:1 #6a8fd8)}"
        "QPushButton:pressed{background:#4a6fb8}")
    btn.clicked.connect(dlg.accept)
    brow = QHBoxLayout()
    brow.addStretch(); brow.addWidget(btn); brow.addStretch()
    inner.addLayout(brow)
    dlg.setFixedSize(350, 260)
    g = app.primaryScreen().availableGeometry()
    dlg.move((g.width() - 350) // 2, (g.height() - 260) // 2)
    dlg.exec_()
    sys.exit(0)
