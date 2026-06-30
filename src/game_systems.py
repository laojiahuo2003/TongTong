"""
游戏系统模块 — 签到 / 每日任务
所有数据存储在 game_data.json 中，独立于 pet_save.json。
"""
import json
import os
import time
from datetime import date, timedelta

from src.user_data import game_data_path

DATA_FILE = game_data_path()

_TEST_UNLIMITED_COINS: bool = False

# ══════════════════════════════════════════════════════════════════════
#  默认数据结构
# ══════════════════════════════════════════════════════════════════════
def _default_data():
    return {
        "coins": 50,                    # 金币（签到/任务奖励）
        "sign_in": {
            "last_date": "",            # "2026-04-30"
            "streak": 0,                # 连续签到天数
            "total_days": 0,            # 累计签到天数
        },
        "tasks": {
            "date": "",                 # 任务日期
            "progress": {},             # {"feed_2": 0, "pet_3": 0, ...}
            "claimed": [],              # 已领取的任务 id
        },
    }


# ══════════════════════════════════════════════════════════════════════
#  每日任务定义 — 每天从轮换池中选出 7 个，保证天天有新鲜感
# ══════════════════════════════════════════════════════════════════════
_TASK_ALWAYS = [
    {"id": "login",     "name": "每日登录",   "desc": "今天打开桌宠",  "target": 1, "stat": "login", "reward": 5},
]

_TASK_POOL = [
    {"id": "feed_1",    "name": "按时吃饭",   "desc": "喂食 1 次",     "target": 1, "stat": "feed",   "reward": 8},
    {"id": "feed_2",    "name": "投喂达人",   "desc": "喂食 2 次",     "target": 2, "stat": "feed",   "reward": 15},
    {"id": "feed_3",    "name": "美食三连",   "desc": "喂食 3 次",     "target": 3, "stat": "feed",   "reward": 20},
    {"id": "pet_2",     "name": "友好问候",   "desc": "摸头 2 次",     "target": 2, "stat": "pet",    "reward": 10},
    {"id": "pet_3",     "name": "摸摸大师",   "desc": "摸头 3 次",     "target": 3, "stat": "pet",    "reward": 15},
    {"id": "pet_5",     "name": "温柔抚摸",   "desc": "摸头 5 次",     "target": 5, "stat": "pet",    "reward": 20},
    {"id": "play_1",    "name": "游戏时光",   "desc": "玩游戏 1 次",   "target": 1, "stat": "play",   "reward": 10},
    {"id": "play_2",    "name": "双倍快乐",   "desc": "玩游戏 2 次",   "target": 2, "stat": "play",   "reward": 18},
    {"id": "play_3",    "name": "游戏达人",   "desc": "玩游戏 3 次",   "target": 3, "stat": "play",   "reward": 25},
    {"id": "study_1",   "name": "专注时刻",   "desc": "学习 1 次",     "target": 1, "stat": "study",  "reward": 15},
    {"id": "study_2",   "name": "求知若渴",   "desc": "学习 2 次",     "target": 2, "stat": "study",  "reward": 25},
    {"id": "study_3",   "name": "学霸模式",   "desc": "学习 3 次",     "target": 3, "stat": "study",  "reward": 30},
    {"id": "chat_1",    "name": "有问必答",   "desc": "聊天 1 次",     "target": 1, "stat": "chat",   "reward": 10},
    {"id": "chat_2",    "name": "日常问候",   "desc": "聊天 2 次",     "target": 2, "stat": "chat",   "reward": 15},
    {"id": "chat_3",    "name": "话匣子",     "desc": "聊天 3 次",     "target": 3, "stat": "chat",   "reward": 20},
    {"id": "cat_1",     "name": "猫猫时光",   "desc": "变猫猫 1 次",   "target": 1, "stat": "cat",    "reward": 10},
    {"id": "cat_2",     "name": "喵星人",     "desc": "变猫猫 2 次",   "target": 2, "stat": "cat",    "reward": 18},
    {"id": "cat_3",     "name": "猫猫达人",   "desc": "变猫猫 3 次",   "target": 3, "stat": "cat",    "reward": 25},
    {"id": "sleep_1",   "name": "小憩一下",   "desc": "睡觉 1 次",     "target": 1, "stat": "sleep",  "reward": 8},
    {"id": "sleep_2",   "name": "规律作息",   "desc": "睡觉 2 次",     "target": 2, "stat": "sleep",  "reward": 18},
    {"id": "sleep_3",   "name": "安睡达人",   "desc": "睡觉 3 次",     "target": 3, "stat": "sleep",  "reward": 25},
]


def _pick_daily_tasks(date_str: str) -> list[dict]:
    """根据日期确定性地从池中选出 7 个轮换任务 + 1 个固定任务 = 8 个"""
    d = date.fromisoformat(date_str)
    doy = d.timetuple().tm_yday
    by_stat: dict[str, list] = {}
    for t in _TASK_POOL:
        by_stat.setdefault(t["stat"], []).append(t)
    selected = []
    for i, stat in enumerate(sorted(by_stat.keys())):
        options = by_stat[stat]
        selected.append(options[(doy + i) % len(options)])
    return _TASK_ALWAYS + selected


DAILY_TASKS = _pick_daily_tasks(str(date.today()))


# ══════════════════════════════════════════════════════════════════════
#  GameSystems 主类
# ══════════════════════════════════════════════════════════════════════
class GameSystems:
    def __init__(self):
        self._data = _default_data()
        self._today_stats = {
            "feed": 0, "pet": 0, "play": 0, "cat": 0,
            "online": 0, "login": 1, "study": 0, "chat": 0, "sleep": 0,
        }
        self._total_coins_earned = 0
        self.load()
        self._init_today_tasks()

    # ── 存取 ─────────────────────────────────────────────────────────
    def load(self):
        if not os.path.exists(DATA_FILE):
            return
        try:
            with open(DATA_FILE, "r", encoding="utf-8") as f:
                saved = json.load(f)
            for k in self._data:
                if k in saved:
                    self._data[k] = saved[k]
            self._total_coins_earned = saved.get("_total_coins_earned", 0)
        except Exception:
            pass

    def save(self):
        d = dict(self._data)
        d["_total_coins_earned"] = self._total_coins_earned
        try:
            with open(DATA_FILE, "w", encoding="utf-8") as f:
                json.dump(d, f, ensure_ascii=False, indent=2)
        except Exception:
            pass

    @property
    def coins(self) -> int:
        if _TEST_UNLIMITED_COINS:
            return 99999
        return self._data["coins"]

    def _add_coins(self, n: int):
        self._data["coins"] += n
        self._total_coins_earned += n

    def add_coins(self, n: int):
        """公开入口：由大脑 (LLM) 或输入奖励调用，添加金币。"""
        self._add_coins(n)

    # ── 签到 ─────────────────────────────────────────────────────────
    def can_sign_in(self) -> bool:
        return self._data["sign_in"]["last_date"] != str(date.today())

    def do_sign_in(self) -> dict:
        """返回 {"coins": 奖励数, "streak": 连签天数, "msg": 提示}"""
        today = str(date.today())
        si = self._data["sign_in"]
        if si["last_date"] == today:
            return {"coins": 0, "streak": si["streak"], "msg": "今天已经签到过了~"}

        yesterday = str(date.today() - timedelta(days=1))
        if si["last_date"] == yesterday:
            si["streak"] += 1
        else:
            si["streak"] = 1

        si["last_date"] = today
        si["total_days"] += 1

        # 奖励：基础10 + 连签加成
        reward = 10 + min(si["streak"], 7) * 5
        self._add_coins(reward)
        self.save()
        return {"coins": reward, "streak": si["streak"],
                "msg": f"签到成功！连续 {si['streak']} 天，获得 {reward} 金币"}

    # ── 每日任务 ─────────────────────────────────────────────────────
    def _init_today_tasks(self):
        global DAILY_TASKS
        today = str(date.today())
        t = self._data["tasks"]
        if t["date"] != today:
            DAILY_TASKS = _pick_daily_tasks(today)
            t["date"] = today
            t["progress"] = {task["id"]: 0 for task in DAILY_TASKS}
            t["claimed"] = []
            t["progress"]["login"] = 1

    def record_action(self, action: str, amount: int = 1):
        """记录一次动作，action 是 feed/pet/play/online/study/chat"""
        self._today_stats[action] = self._today_stats.get(action, 0) + amount
        for task in DAILY_TASKS:
            if task["stat"] == action:
                self._data["tasks"]["progress"][task["id"]] = self._today_stats[action]

    def get_tasks_status(self) -> list[dict]:
        """返回 [{"id", "name", "desc", "progress", "target", "done", "claimed", "reward"}, ...]"""
        self._init_today_tasks()
        result = []
        for task in DAILY_TASKS:
            tid = task["id"]
            prog = self._data["tasks"]["progress"].get(tid, 0)
            result.append({
                "id": tid,
                "stat": task["stat"],
                "name": task["name"],
                "desc": task["desc"],
                "progress": min(prog, task["target"]),
                "target": task["target"],
                "done": prog >= task["target"],
                "claimed": tid in self._data["tasks"]["claimed"],
                "reward": task["reward"],
            })
        return result

    def claim_task(self, task_id: str) -> str:
        """领取任务奖励，返回提示信息"""
        for task in DAILY_TASKS:
            if task["id"] == task_id:
                prog = self._data["tasks"]["progress"].get(task_id, 0)
                if prog < task["target"]:
                    return "任务还没完成哦~"
                if task_id in self._data["tasks"]["claimed"]:
                    return "奖励已经领过了~"
                self._data["tasks"]["claimed"].append(task_id)
                self._add_coins(task["reward"])
                self.save()
                return f"领取成功！获得 {task['reward']} 金币"
        return "任务不存在"

