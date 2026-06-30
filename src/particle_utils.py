"""
粒子系统辅助 — 粒子列表的通用更新与生命周期管理。

从 main.py 的 5 种粒子系统（键盘火花、点击粒子、点击波纹、
滚轮粒子、右键粒子）中抽取出的公共模式。
"""
from __future__ import annotations


def tick_particles(
    particles: list[dict],
    dt: float,
    gravity: float = 0.0,
    max_count: int = 0,
) -> list[dict]:
    """
    对所有粒子推进一步物理更新，过滤死亡粒子。

    每个粒子 dict 需要包含:
        "life": float   — 剩余生命（秒），会被 -= dt
        "x":   float   — 相对 x 位置
        "y":   float   — 相对 y 位置
        "vx":  float   — x 方向速度
        "vy":  float   — y 方向速度
    可选:
        "rotation": float     — 如果存在且 "rot_speed" 存在，自动旋转
        "rot_speed": float

    Args:
        particles: 粒子列表（原地修改）
        dt: 时间步长
        gravity: y 方向重力加速度（像素/秒²），默认 0
        max_count: 粒子数量上限，0 表示不限制；超出时保留最新的

    Returns:
        过滤后的粒子列表（新列表，不影响原列表引用）
    """
    for p in particles:
        p["life"] -= dt
        p["x"] += p["vx"] * dt
        p["y"] += p["vy"] * dt
        if gravity:
            p["vy"] += gravity * dt
        if "rot_speed" in p:
            p["rotation"] = p.get("rotation", 0.0) + p["rot_speed"] * dt

    alive = [p for p in particles if p["life"] > 0]

    if max_count > 0 and len(alive) > max_count:
        alive = alive[-max_count:]

    return alive
