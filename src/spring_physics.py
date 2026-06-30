"""
弹簧物理工具 — 纯函数，无 Qt 依赖，可单测。

提供两种动画驱动原语：
  - spring_tick: 欠阻尼弹簧-阻尼器系统，用于弹性动画
  - lerp_to: 指数衰减，用于平滑趋近

两种原语覆盖了桌宠所有交互动画效果（挤压、拉伸、缩放、弹跳）。
"""
from __future__ import annotations


def spring_tick(
    value: float,
    vel: float,
    target: float,
    stiffness: float,
    damping: float,
    dt: float,
) -> tuple[float, float]:
    """
    欠阻尼弹簧-阻尼器系统，推进一步。

    经典 P-D 控制：
      acceleration = stiffness * (target - value)
      velocity += acceleration * dt
      velocity *= (1 - damping * dt)          （阻尼衰减）
      position += velocity * dt

    Returns:
        (new_value, new_velocity)
    """
    vel += (target - value) * stiffness * dt
    vel *= max(0.0, 1.0 - damping * dt)
    value += vel * dt
    return value, vel


def spring_converged(
    value: float,
    vel: float,
    target: float = 1.0,
    eps_pos: float = 0.005,
    eps_vel: float = 0.01,
) -> bool:
    """检查弹簧是否已收敛到目标值附近。"""
    return abs(value - target) < eps_pos and abs(vel) < eps_vel


def lerp_to(value: float, target: float, rate: float, dt: float) -> float:
    """
    指数衰减趋近目标值。

    等价于: value += (target - value) * (1 - e^(-rate * dt))
    使用 min(1, rate * dt) 近似，避免 dt 过大时 overshoot。
    """
    return value + (target - value) * min(1.0, dt * rate)
