import json
import math
import os
import random
import time
from enum import Enum, auto
from src.user_data import pet_save_path


class PetMood(Enum):
    HAPPY = auto()
    NORMAL = auto()
    SAD = auto()
    HUNGRY = auto()   # 保留兼容，不再主动触发
    SLEEPY = auto()
    SLEEPING = auto()


class PetAction(Enum):
    IDLE = auto()
    WALK_LEFT = auto()
    WALK_RIGHT = auto()
    SLEEP = auto()
    EAT = auto()
    PLAY = auto()
    DRAG = auto()
    FALL = auto()
    DANCE = auto()
    WAVE = auto()
    CLING = auto()
    LAND = auto()
    GET_UP = auto()
    CAT = auto()
    STUDY = auto()


class PetState:
    SAVE_FILE = pet_save_path()

    def __init__(self):
        self.name = "蓝团子"

        # ════ 核心四属性（自动调节，无需玩家维护）════
        self.energy = 60.0          # 精力：昼夜节律 + 老大疲劳共感
        self.happiness = 60.0       # 心情：自主波动 + 事件调节
        self.playfulness = 50.0     # 调皮度：缓慢随机游走（损友 ↔ 小棉袄）
        self.inspiration = 30.0     # 灵感值：低位徘徊 + 随机迸发

        # ════ 保留兼容字段（不再主动变化）════
        self.hunger = 80.0
        self.intimacy = 10.0

        self.level = 1
        self.exp = 0
        self.age_days = 0
        self.birth_time = time.time()
        self.last_update = time.time()
        self.current_action = PetAction.IDLE
        self.current_mood = PetMood.NORMAL
        self.is_sleeping = False
        self.is_new = True

        # 内部计时器
        self._mood_timer = 0.0           # 心情随机波动
        self._playfulness_timer = 0.0    # 调皮度游走
        self._inspiration_timer = 0.0    # 灵感迸发计时
        self._inspiration_boost = 0.0    # 灵感迸发强度（0~1，>0 表示正在迸发中）

        # ── 今日 / 累计统计 ──────────────────────────────────────
        self.total_keystrokes: int = 0
        self.total_mouse_clicks: int = 0
        self.total_pet_times: int = 0
        self.total_feed_times: int = 0
        self.total_study_times: int = 0
        self.total_chat_times: int = 0
        self.total_online_seconds: float = 0

        self._session_start = time.time()
        self.load()

    # ════════════════════════════════════════════════════════════════
    #  主更新
    # ════════════════════════════════════════════════════════════════

    def update(self, dt_seconds, hour=None, idle_seconds=0.0,
               continuous_work_min=0.0, is_owner_active=False):
        """每帧调用。hour / idle_seconds / continuous_work_min 由 main.py 传入。"""
        if hour is None:
            hour = time.localtime().tm_hour

        self._update_energy(dt_seconds, hour, continuous_work_min)
        self._update_happiness(dt_seconds, idle_seconds, is_owner_active)
        self._update_playfulness(dt_seconds)
        self._update_inspiration(dt_seconds)

        self._update_mood()
        self._update_level(dt_seconds)
        self.last_update = time.time()
        self.total_online_seconds += dt_seconds

    # ════════════════════════════════════════════════════════════════
    #  精力 — 昼夜节律 + 老大疲劳共感
    # ════════════════════════════════════════════════════════════════

    @staticmethod
    def _energy_baseline(hour: float) -> float:
        """24h 正弦基线。11 点峰值 ~85，23 点低谷 ~18。"""
        return 50.0 + 35.0 * math.sin((hour - 8.0) * math.pi / 12.0)

    def _update_energy(self, dt: float, hour: float, continuous_work_min: float):
        if self.is_sleeping:
            self.energy = min(100.0, self.energy + 0.08 * dt)
            return

        baseline = self._energy_baseline(hour)

        # 老大连续工作 > 1h → 每多 1h 基线 -5，最多 -25
        if continuous_work_min > 60:
            overtime_hours = (continuous_work_min - 60) / 60.0
            work_penalty = min(25.0, overtime_hours * 5.0)
        else:
            work_penalty = 0.0

        target = max(10.0, baseline - work_penalty)
        drift_rate = 0.02  # 每秒 2%，约 30 分钟完成明显调整
        self.energy += (target - self.energy) * drift_rate * dt
        self.energy = max(5.0, min(100.0, self.energy))

    # ════════════════════════════════════════════════════════════════
    #  心情 — 自主波动 + 事件调节
    # ════════════════════════════════════════════════════════════════

    def _update_happiness(self, dt: float, idle_seconds: float,
                          is_owner_active: bool):
        if self.is_sleeping:
            return  # 睡眠中心情不变

        # 1. 自主随机波动（每 ~5 分钟一次，±4 点）
        self._mood_timer += dt
        if self._mood_timer >= 300.0:
            self._mood_timer -= 300.0
            self.happiness += random.uniform(-4.0, 4.0)

        # 2. 缓慢回归基线 55
        self.happiness += (55.0 - self.happiness) * 0.003 * dt

        # 3. 老大事件
        if idle_seconds > 900:          # 被忽视 > 15 分钟
            self.happiness -= 0.008 * dt
        elif is_owner_active:
            self.happiness += 0.002 * dt  # 有参与感

        self.happiness = max(10.0, min(100.0, self.happiness))

    # ════════════════════════════════════════════════════════════════
    #  调皮度 — 缓慢随机游走
    # ════════════════════════════════════════════════════════════════

    def _update_playfulness(self, dt: float):
        self._playfulness_timer += dt
        if self._playfulness_timer >= 600.0:   # 每 10 分钟一步
            self._playfulness_timer -= 600.0
            step = random.uniform(-6.0, 6.0)
            # 软边界：靠近边缘时回弹力增强
            if self.playfulness > 80:
                step -= 3.0
            elif self.playfulness < 20:
                step += 3.0
            self.playfulness += step
            self.playfulness = max(5.0, min(95.0, self.playfulness))

    # ════════════════════════════════════════════════════════════════
    #  灵感值 — 低位徘徊 + 随机迸发
    # ════════════════════════════════════════════════════════════════

    def _update_inspiration(self, dt: float):
        # 灵感迸发衰减
        if self._inspiration_boost > 0:
            self._inspiration_boost = max(0.0, self._inspiration_boost - 0.015 * dt)
            self.inspiration = 20.0 + self._inspiration_boost * 80.0
            if self._inspiration_boost <= 0:
                self.inspiration = max(10.0, min(55.0, self.inspiration))
            return  # 迸发期间不漂移

        # 低位随机漂移（15~55 区间）
        self._inspiration_timer += dt
        if self._inspiration_timer >= 300.0:   # 每 5 分钟
            self._inspiration_timer -= 300.0
            drift = random.uniform(-5.0, 5.0)
            self.inspiration += drift
            self.inspiration = max(10.0, min(55.0, self.inspiration))

            # 灵感迸发检测（~5%/小时 ≈ 每 5 分钟 ~0.4%）
            if random.random() < 0.004:
                self._inspiration_boost = random.uniform(0.7, 1.0)
                self.inspiration = 20.0 + self._inspiration_boost * 80.0
                self.happiness = min(100.0, self.happiness + 5.0)

    # ════════════════════════════════════════════════════════════════
    #  心情判定
    # ════════════════════════════════════════════════════════════════

    def _update_mood(self):
        if self.is_sleeping:
            self.current_mood = PetMood.SLEEPING
        elif self.energy < 20:
            self.current_mood = PetMood.SLEEPY
        elif self.happiness > 75:
            self.current_mood = PetMood.HAPPY
        elif self.happiness < 30:
            self.current_mood = PetMood.SAD
        else:
            self.current_mood = PetMood.NORMAL

    def _update_level(self, dt: float):
        self.exp += 0.01 * dt
        if self.exp >= self.level * 100:
            self.exp = 0
            self.level += 1
        self.age_days = (time.time() - self.birth_time) / 86400

    # ════════════════════════════════════════════════════════════════
    #  互动方法
    # ════════════════════════════════════════════════════════════════

    def feed(self):
        if self.is_sleeping:
            return "Zzz...正在睡觉呢..."
        self.happiness = min(100, self.happiness + 8)
        self.total_feed_times += 1
        return "好吃！谢谢~"

    def pet_touch(self):
        if self.is_sleeping:
            return "嗯...别闹...在睡觉..."
        self.happiness = min(100, self.happiness + 12)
        self.total_pet_times += 1
        return "嘿嘿~舒服~" if self.happiness > 85 else "摸摸头~"

    def sleep(self):
        if self.is_sleeping:
            return "已经在睡觉了哦~"
        self.is_sleeping = True
        self.current_action = PetAction.SLEEP
        self.current_mood = PetMood.SLEEPING
        return "晚安~Zzz..."

    def wake_up(self):
        self.is_sleeping = False
        self.current_action = PetAction.IDLE
        self.happiness = min(100, self.happiness + 10)
        return "睡醒了！精神满满~"

    def get_status_text(self):
        mood_text = {
            PetMood.HAPPY: "😊 开心", PetMood.NORMAL: "😐 一般",
            PetMood.SAD: "😢 难过", PetMood.HUNGRY: "🍖 饿了",
            PetMood.SLEEPY: "😴 困了", PetMood.SLEEPING: "💤 睡觉中",
        }
        return mood_text.get(self.current_mood, "😐 一般")

    def get_online_str(self) -> str:
        total = int(self.total_online_seconds)
        h = total // 3600
        m = (total % 3600) // 60
        if h > 0:
            return f"{h}小时{m}分钟"
        return f"{m}分钟"

    # ════════════════════════════════════════════════════════════════
    #  持久化
    # ════════════════════════════════════════════════════════════════

    def save(self):
        data = {
            "name": self.name, "is_new": self.is_new,
            "energy": self.energy, "happiness": self.happiness,
            "playfulness": self.playfulness, "inspiration": self.inspiration,
            "hunger": self.hunger, "intimacy": self.intimacy,
            "level": self.level, "exp": self.exp,
            "birth_time": self.birth_time, "last_update": time.time(),
            "inspiration_boost": self._inspiration_boost,
            "total_keystrokes": self.total_keystrokes,
            "total_mouse_clicks": self.total_mouse_clicks,
            "total_pet_times": self.total_pet_times,
            "total_feed_times": self.total_feed_times,
            "total_study_times": self.total_study_times,
            "total_chat_times": self.total_chat_times,
            "total_online_seconds": self.total_online_seconds,
        }
        try:
            with open(self.SAVE_FILE, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
        except Exception:
            pass

    def load(self):
        if not os.path.exists(self.SAVE_FILE):
            self.is_new = True
            return
        try:
            with open(self.SAVE_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            self.name = data.get("name", self.name)
            self.is_new = data.get("is_new", False)
            self.energy = data.get("energy", self.energy)
            self.happiness = data.get("happiness", self.happiness)
            self.playfulness = data.get("playfulness", self.playfulness)
            self.inspiration = data.get("inspiration", self.inspiration)
            self.hunger = data.get("hunger", self.hunger)
            self.intimacy = data.get("intimacy", self.intimacy)
            self.level = data.get("level", self.level)
            self.exp = data.get("exp", self.exp)
            self.birth_time = data.get("birth_time", self.birth_time)
            self._inspiration_boost = data.get("inspiration_boost", 0.0)

            # 离线时间调整：各属性向当前时段自然基线靠拢
            elapsed = time.time() - data.get("last_update", time.time())
            hours_elapsed = elapsed / 3600
            if 0 < hours_elapsed < 168:  # 最多处理一周离线
                now_hour = time.localtime().tm_hour
                target_energy = self._energy_baseline(now_hour)
                self.energy += (target_energy - self.energy) * min(1.0, hours_elapsed * 0.1)
                self.happiness += (55.0 - self.happiness) * min(1.0, hours_elapsed * 0.05)
                self.playfulness += (50.0 - self.playfulness) * min(1.0, hours_elapsed * 0.05)

            # 累计统计
            self.total_keystrokes = data.get("total_keystrokes", 0)
            self.total_mouse_clicks = data.get("total_mouse_clicks", 0)
            self.total_pet_times = data.get("total_pet_times", 0)
            self.total_feed_times = data.get("total_feed_times", 0)
            self.total_study_times = data.get("total_study_times", 0)
            self.total_chat_times = data.get("total_chat_times", 0)
            self.total_online_seconds = data.get("total_online_seconds", 0.0)
        except Exception:
            self.is_new = True
