import unittest
from src.rest_reminder import (RestReminderCore, RestReminderEvent,
                                 RestReminderState, DEFAULT_CONFIG, REST_TIPS)


class FakeClock:
    def __init__(self, t=1000.0):
        self.t = t
    def __call__(self):
        return self.t
    def advance(self, dt):
        self.t += dt


# 测试用小配置:1 分钟工作,1 分钟休息,0.5 分钟空闲重置,0.5 分钟冷却
TEST_CFG = {
    "work_duration": 1,
    "rest_duration": 1,
    "idle_reset_threshold": 0.5,
    "snooze_duration": 0.5,
    "enabled": True,
}


class TestRestReminderCore(unittest.TestCase):
    def _mk(self, cfg=None):
        clk = FakeClock()
        r = RestReminderCore(config=(cfg if cfg is not None else dict(TEST_CFG)),
                             now_fn=clk)
        return r, clk

    # ── 初始状态 ────────────────────────────────────────────────────
    def test_initial_state_is_idle(self):
        r, _ = self._mk()
        self.assertEqual(r.state, RestReminderState.IDLE)
        self.assertEqual(r.get_work_progress(), 0.0)
        self.assertEqual(r.get_current_tip(), "")

    # ── IDLE → ACTIVE ──────────────────────────────────────────────
    def test_idle_to_active_on_activity(self):
        r, clk = self._mk()
        ev = r.update(0.1, 0.0)  # idle_seconds=0 → 活跃
        self.assertEqual(ev, RestReminderEvent.NONE)
        self.assertEqual(r.state, RestReminderState.ACTIVE)

    def test_idle_stays_idle_without_activity(self):
        r, clk = self._mk()
        ev = r.update(0.1, 120.0)  # idle_seconds=120 → 不活跃
        self.assertEqual(r.state, RestReminderState.IDLE)

    # ── ACTIVE → REMINDING ─────────────────────────────────────────
    def test_active_to_reminding_after_work_duration(self):
        r, clk = self._mk()
        r.update(0.1, 0.0)                     # IDLE → ACTIVE
        clk.advance(60)                          # 1 分钟工作时间
        ev = r.update(0.1, 0.0)
        self.assertEqual(ev, RestReminderEvent.TIME_TO_REST)
        self.assertEqual(r.state, RestReminderState.REMINDING)

    def test_no_remind_before_work_duration(self):
        r, clk = self._mk()
        r.update(0.1, 0.0)
        clk.advance(30)
        ev = r.update(0.1, 0.0)
        self.assertEqual(ev, RestReminderEvent.NONE)
        self.assertEqual(r.state, RestReminderState.ACTIVE)

    # ── 稍后提醒（snooze）────────────────────────────────────────────
    def test_snooze_returns_to_active(self):
        r, clk = self._mk()
        r.update(0.1, 0.0)
        clk.advance(60)
        r.update(0.1, 0.0)                      # TIME_TO_REST
        r.snooze()
        self.assertEqual(r.state, RestReminderState.ACTIVE)

    def test_snooze_cooldown_prevents_remind(self):
        r, clk = self._mk()
        r.update(0.1, 0.0)
        clk.advance(60)
        r.update(0.1, 0.0)                      # TIME_TO_REST
        r.snooze()
        # 冷却期内
        clk.advance(20)
        ev = r.update(0.1, 0.0)
        self.assertEqual(ev, RestReminderEvent.NONE)  # 冷却中 + 工作时间不够

    def test_snooze_cooldown_expired_allows_remind(self):
        r, clk = self._mk()
        r.update(0.1, 0.0)
        clk.advance(60)
        r.update(0.1, 0.0)                      # TIME_TO_REST
        r.snooze()
        clk.advance(30)                           # 冷却过期
        r.update(0.1, 0.0)
        clk.advance(30)                           # 工作 30s + 之前 30s... actually work_start reset
        # snooze resets work_start, need full work_duration again
        # 30s elapsed since snooze, need 60s total → 30 more
        # Actually: work_start = now at snooze time.
        # clk.advance(30) → now = 1090, work_start was 1060.
        # work_elapsed = 30, need 60. Not yet.
        # Then clk.advance(30) → now = 1120, work_start = 1060...
        # Hmm the logic is: after snooze, work_start = now = 1060.
        # After advances: 1060+30=1090 (first advance), then 1090+30=1120.
        # So work_elapsed = 1120 - 1060 = 60. Should trigger.
        ev = r.update(0.1, 0.0)
        self.assertEqual(ev, RestReminderEvent.TIME_TO_REST)

    # ── 关闭提醒（dismiss）────────────────────────────────────────────
    def test_dismiss_returns_to_active(self):
        r, clk = self._mk()
        r.update(0.1, 0.0)
        clk.advance(60)
        r.update(0.1, 0.0)                      # TIME_TO_REST
        r.dismiss()
        self.assertEqual(r.state, RestReminderState.ACTIVE)
        clk.advance(60)
        ev = r.update(0.1, 0.0)
        self.assertEqual(ev, RestReminderEvent.TIME_TO_REST)

    # ── 自然休息检测 ────────────────────────────────────────────────
    def test_natural_break_resets_to_idle(self):
        r, clk = self._mk()
        r.update(0.1, 0.0)                      # IDLE → ACTIVE
        clk.advance(20)
        r.update(0.1, 0.0)
        # idle_reset_threshold = 0.5 min = 30s，传入 60s 空闲触发自然休息
        ev = r.update(0.1, 60.0)
        self.assertEqual(r.state, RestReminderState.IDLE)
        self.assertEqual(ev, RestReminderEvent.NONE)

    # ── 休息流程（RESTING）───────────────────────────────────────────
    def test_start_rest_enters_resting(self):
        r, clk = self._mk()
        r.update(0.1, 0.0)
        clk.advance(60)
        r.update(0.1, 0.0)
        r.start_rest()
        self.assertEqual(r.state, RestReminderState.RESTING)
        self.assertGreater(r.get_rest_remaining(), 0)
        self.assertNotEqual(r.get_current_tip(), "")

    def test_rest_completes_after_duration(self):
        r, clk = self._mk()
        r.update(0.1, 0.0)
        clk.advance(60)
        r.update(0.1, 0.0)
        r.start_rest()
        clk.advance(60)                           # 1 分钟休息
        ev = r.update(0.1, 0.0)
        self.assertEqual(ev, RestReminderEvent.REST_COMPLETED)
        self.assertEqual(r.state, RestReminderState.IDLE)

    def test_tip_rotates(self):
        r, clk = self._mk()
        r.update(0.1, 0.0)
        clk.advance(60)
        r.update(0.1, 0.0)
        r.start_rest()
        # 第一条提示
        tip0 = r.get_current_tip()
        self.assertEqual(tip0, REST_TIPS[0])
        # 20 秒后切换
        clk.advance(20)
        r.update(0.1, 0.0)
        self.assertEqual(r.get_current_tip(), REST_TIPS[1])
        # 再 20 秒
        clk.advance(20)
        r.update(0.1, 0.0)
        self.assertEqual(r.get_current_tip(), REST_TIPS[2])

    def test_tip_wraps_around(self):
        # 需要足够长的休息时间让提示语轮完一圈
        long_rest_cfg = dict(TEST_CFG)
        long_rest_cfg["rest_duration"] = 5   # 5 分钟,足够轮播
        r, clk = self._mk(cfg=long_rest_cfg)
        r.update(0.1, 0.0)
        clk.advance(60)
        r.update(0.1, 0.0)
        r.start_rest()
        # 跳过所有提示一轮(6 条 × 20 秒)
        clk.advance(len(REST_TIPS) * 20)
        r.update(0.1, 0.0)
        # 应该回到第一条
        self.assertEqual(r.get_current_tip(), REST_TIPS[0])

    # ── 工作进度 ────────────────────────────────────────────────────
    def test_work_progress(self):
        r, clk = self._mk()
        r.update(0.1, 0.0)
        clk.advance(30)
        r.update(0.1, 0.0)
        self.assertAlmostEqual(r.get_work_progress(), 0.5, delta=0.05)

    def test_work_progress_zero_when_idle(self):
        r, _ = self._mk()
        self.assertEqual(r.get_work_progress(), 0.0)

    # ── 禁用 ────────────────────────────────────────────────────────
    def test_disabled_returns_none(self):
        r, clk = self._mk()
        r.enabled = False
        ev = r.update(0.1, 0.0)
        self.assertEqual(ev, RestReminderEvent.NONE)
        self.assertEqual(r.state, RestReminderState.IDLE)

    def test_disable_resets_state(self):
        r, clk = self._mk()
        r.update(0.1, 0.0)                      # ACTIVE
        clk.advance(60)
        r.update(0.1, 0.0)                      # REMINDING
        r.enabled = False
        self.assertEqual(r.state, RestReminderState.IDLE)

    # ── reset ───────────────────────────────────────────────────────
    def test_reset_clears_everything(self):
        r, clk = self._mk()
        r.update(0.1, 0.0)
        clk.advance(60)
        r.update(0.1, 0.0)                      # REMINDING
        r.reset()
        self.assertEqual(r.state, RestReminderState.IDLE)
        self.assertAlmostEqual(r.get_work_progress(), 0.0)
        self.assertEqual(r.get_current_tip(), "")

    # ── 默认配置 ────────────────────────────────────────────────────
    def test_default_config_values(self):
        r = RestReminderCore()
        self.assertEqual(r.cfg["work_duration"], 45)
        self.assertEqual(r.cfg["rest_duration"], 5)
        self.assertEqual(r.cfg["idle_reset_threshold"], 5)  # 与宠物睡眠阈值一致
        self.assertEqual(r.cfg["snooze_duration"], 5)
        self.assertTrue(r.cfg["enabled"])

    def test_merge_config(self):
        r = RestReminderCore(config={"work_duration": 30, "enabled": False})
        self.assertEqual(r.cfg["work_duration"], 30)
        self.assertFalse(r.cfg["enabled"])
        self.assertEqual(r.cfg["idle_reset_threshold"], 5)

    # ── 休息进度查询 ────────────────────────────────────────────────
    def test_rest_progress(self):
        r, clk = self._mk()
        r.update(0.1, 0.0)
        clk.advance(60)
        r.update(0.1, 0.0)
        r.start_rest()
        clk.advance(30)                           # 一半
        r.update(0.1, 0.0)
        self.assertAlmostEqual(r.get_rest_progress(), 0.5, delta=0.05)

    def test_tip_empty_when_not_resting(self):
        r, _ = self._mk()
        self.assertEqual(r.get_current_tip(), "")


if __name__ == "__main__":
    unittest.main()
