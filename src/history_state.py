"""
分层记忆存储 — 类人记忆系统。

核心理念：越靠近现在的记忆粒度越细，越远的越浓缩。
  - raw 层：保留最近 N 条原始条目（每条约 15 分钟的活动总结）
  - hourly 层：超过阈值后，最旧的 raw 条目压缩为每小时一段
  - old 层：hourly 超过阈值后，最旧的条目压缩为一段总摘要

数量驱动：当某一层级积累超过 compact_threshold 条，触发压缩。
供大脑 (LLM) 使用 build_context() 获取分层上下文。
"""
from dataclasses import dataclass, field
import time


@dataclass
class HistoryEntry:
    ts: float          # Unix timestamp
    text: str          # Summary text
    level: str = "raw"  # "raw" | "hourly" | "old"


class HistoryStateStore:
    """分层活动历史存储。

    自动管理记忆生命周期：
      add_entry() → raw 层
      _compact() → raw 数量超标迁移到 hourly，hourly 数量超标迁移到 old
      _check_llm_compact() → 触发异步 LLM 压缩（事件驱动）
    """

    KEEP_RECENT = 3          # 每层压缩后保留最近 N 条
    OLD_COMPACT_LENGTH = 500  # old 字符串超过此长度触发 LLM 再压缩

    def __init__(self, compact_threshold: int = 10):
        self._raw_entries: list[HistoryEntry] = []      # 近期原始条目
        self._hourly_summaries: list[HistoryEntry] = []  # 压缩后的按小时摘要
        self._old_summary: str = ""                      # 更早的总摘要
        self._old_summary_ts: float = 0.0
        self._compact_threshold: int = max(3, compact_threshold)  # 最少 3

        # LLM 异步压缩回调（由外部注入，在 _check_llm_compact 中调用）
        self._llm_compact_callback: callable = None

    # ── compact_threshold property ────────────────────────────────

    @property
    def compact_threshold(self) -> int:
        return self._compact_threshold

    @compact_threshold.setter
    def compact_threshold(self, value: int):
        self._compact_threshold = max(3, value)

    @property
    def keep_recent(self) -> int:
        return self.KEEP_RECENT

    # ── LLM 回调注入 ─────────────────────────────────────────────

    def set_llm_compact_callback(self, callback: callable):
        """注入 LLM 压缩回调，供 _check_llm_compact 触发异步压缩。

        callback 签名为: (entries_text: str, is_old: bool, replaced: list | None) -> None
        """
        self._llm_compact_callback = callback

    # ── 添加 ────────────────────────────────────────────────────

    def add_entry(self, text: str, ts: float | None = None):
        """添加一条新的活动总结（通常每 ~15 分钟调用一次）。"""
        if ts is None:
            ts = time.time()
        entry = HistoryEntry(ts=ts, text=text, level="raw")
        self._raw_entries.append(entry)
        self._compact()
        self._check_llm_compact()

    # ── 压缩（数量驱动，纯拼接）────────────────────────────────

    def _compact(self):
        """数量驱动的层级迁移。

        raw > compact_threshold → 最旧 (count - KEEP_RECENT) 条按小时桶合并 → 移入 hourly
        hourly > compact_threshold → 最旧 (count - KEEP_RECENT) 条拼接 → 追加到 old
        """
        # ── 1. raw → hourly ──
        raw_count = len(self._raw_entries)
        if raw_count > self._compact_threshold:
            split_idx = raw_count - self.KEEP_RECENT
            to_compact = self._raw_entries[:split_idx]
            self._raw_entries = self._raw_entries[split_idx:]

            if to_compact:
                for hour_key, entries in sorted(self._bucket_by_hour(to_compact).items()):
                    combined = " ".join(e.text for e in entries)
                    mid_ts = entries[len(entries) // 2].ts
                    self._hourly_summaries.append(HistoryEntry(
                        ts=mid_ts, text=combined, level="hourly"
                    ))

        # ── 2. hourly → old ──
        hourly_count = len(self._hourly_summaries)
        if hourly_count > self._compact_threshold:
            split_idx = hourly_count - self.KEEP_RECENT
            to_compact = self._hourly_summaries[:split_idx]
            self._hourly_summaries = self._hourly_summaries[split_idx:]

            if to_compact:
                combined = " ".join(e.text for e in to_compact)
                if self._old_summary:
                    self._old_summary = self._old_summary + " " + combined
                else:
                    self._old_summary = combined
                self._old_summary_ts = time.time()

        # 排序
        self._hourly_summaries.sort(key=lambda e: e.ts)

    def _bucket_by_hour(self, entries: list[HistoryEntry]) -> dict[int, list[HistoryEntry]]:
        """将条目按 Unix 小时分桶。"""
        buckets: dict[int, list[HistoryEntry]] = {}
        for e in entries:
            hour_key = int(e.ts / 3600)
            if hour_key not in buckets:
                buckets[hour_key] = []
            buckets[hour_key].append(e)
        return buckets

    # ── LLM 异步压缩检查（每次 add_entry 后触发）────────────────

    def _check_llm_compact(self):
        """检查是否需要 LLM 异步压缩，通过回调触发。

        - hourly > compact_threshold: 将超出部分送 LLM 高质量压缩
        - old > OLD_COMPACT_LENGTH 字符: 将整个 old 送 LLM 再压缩
        """
        if self._llm_compact_callback is None:
            return

        # 检查 hourly
        hourly_result = self.get_hourly_for_llm_compact()
        if hourly_result:
            text, replaced = hourly_result
            self._llm_compact_callback(text, False, replaced)
            return  # 一次只触发一个 LLM 压缩

        # 检查 old
        old_text = self.get_old_for_llm_compact()
        if old_text:
            self._llm_compact_callback(old_text, True, None)

    # ── 需要 LLM 协助的压缩 ────────────────────────────────────

    def get_hourly_for_llm_compact(self) -> tuple[str, list[HistoryEntry]] | None:
        """返回需要 LLM 压缩的 hourly 条目文本（超过 compact_threshold 时触发）。

        Returns:
            (combined_text, entries_to_replace) or None
        """
        if len(self._hourly_summaries) <= self._compact_threshold:
            return None
        # 取超出阈值的部分
        excess = len(self._hourly_summaries) - self.KEEP_RECENT
        if excess <= 0:
            return None
        to_compact = self._hourly_summaries[:excess]
        combined = "\n".join(
            f"[{_ts_to_time(e.ts)}] {e.text}" for e in to_compact
        )
        return combined, list(to_compact)

    def apply_hourly_compact(self, summary_text: str, replaced: list[HistoryEntry]):
        """用 LLM 压缩后的文本替换被压缩的 hourly 条目。"""
        for e in replaced:
            if e in self._hourly_summaries:
                self._hourly_summaries.remove(e)
        ts = replaced[-1].ts if replaced else time.time()
        self._hourly_summaries.insert(0, HistoryEntry(
            ts=ts, text=summary_text, level="hourly"
        ))

    def get_old_for_llm_compact(self) -> str | None:
        """返回需要 LLM 再压缩的 old 文本（过长时触发）。"""
        if len(self._old_summary) > self.OLD_COMPACT_LENGTH:
            return self._old_summary
        return None

    def apply_old_compact(self, summary_text: str):
        """用 LLM 压缩后的文本替换 old summary。"""
        self._old_summary = summary_text
        self._old_summary_ts = time.time()

    # ── 构建上下文 ──────────────────────────────────────────────

    def build_context(self) -> str:
        """构建分层历史上下文（给 LLM 大脑使用）。

        Returns:
            格式化的历史上下文，从近到远排列。
        """
        parts = []

        # 1. 近期活动（raw 层）
        if self._raw_entries:
            recent = []
            for e in self._raw_entries:
                recent.append(f"· {_ts_to_time(e.ts)} {e.text}")
            parts.append("【近期活动】\n" + "\n".join(recent))

        # 2. 较早活动（hourly 层）
        if self._hourly_summaries:
            earlier = []
            for e in self._hourly_summaries:
                earlier.append(f"· {_ts_to_time(e.ts)} {e.text}")
            parts.append("【较早活动】\n" + "\n".join(earlier))

        # 3. 更早（old 层）
        if self._old_summary:
            parts.append(f"【更早之前】{self._old_summary}")

        return "\n\n".join(parts) if parts else ""

    def delete_entry(self, ts: float, text: str, level: str) -> bool:
        """删除一条活动历史条目。

        Args:
            ts: 时间戳
            text: 条目文本
            level: 层级标签 ("近期" | "较早" | "更早")

        Returns:
            True 如果找到并删除了条目
        """
        if level == "近期":
            for e in self._raw_entries:
                if e.ts == ts and e.text == text:
                    self._raw_entries.remove(e)
                    return True
        elif level == "较早":
            for e in self._hourly_summaries:
                if e.ts == ts and e.text == text:
                    self._hourly_summaries.remove(e)
                    return True
        elif level == "更早":
            if self._old_summary == text:
                self._old_summary = ""
                self._old_summary_ts = 0.0
                return True
        return False

    @property
    def raw_count(self) -> int:
        return len(self._raw_entries)

    @property
    def total_entries(self) -> int:
        return len(self._raw_entries) + len(self._hourly_summaries) + (1 if self._old_summary else 0)

    # ── 序列化 ────────────────────────────────────────────────

    def to_dict(self) -> dict:
        """序列化为字典（用于 JSON 持久化）。"""
        return {
            "raw": [{"ts": e.ts, "text": e.text, "level": e.level} for e in self._raw_entries],
            "hourly": [{"ts": e.ts, "text": e.text, "level": e.level} for e in self._hourly_summaries],
            "old": self._old_summary,
            "old_ts": self._old_summary_ts,
            "_compact_threshold": self._compact_threshold,
        }

    @classmethod
    def from_dict(cls, d: dict, compact_threshold: int = 10) -> "HistoryStateStore":
        """从字典反序列化。"""
        ct = d.get("_compact_threshold", compact_threshold) if isinstance(d, dict) else compact_threshold
        store = cls(compact_threshold=ct)
        if not isinstance(d, dict):
            return store
        for entry_d in d.get("raw", []):
            store._raw_entries.append(HistoryEntry(
                ts=entry_d.get("ts", 0),
                text=entry_d.get("text", ""),
                level=entry_d.get("level", "raw"),
            ))
        for entry_d in d.get("hourly", []):
            store._hourly_summaries.append(HistoryEntry(
                ts=entry_d.get("ts", 0),
                text=entry_d.get("text", ""),
                level=entry_d.get("level", "hourly"),
            ))
        store._old_summary = d.get("old", "")
        store._old_summary_ts = d.get("old_ts", 0.0)
        return store

    def get_all_entries_flat(self) -> list[dict]:
        """获取所有层级的条目（最新在前），供 UI 展示。"""
        entries = []
        for e in self._raw_entries:
            entries.append({"ts": e.ts, "text": e.text, "level": "近期"})
        for e in self._hourly_summaries:
            entries.append({"ts": e.ts, "text": e.text, "level": "较早"})
        if self._old_summary:
            entries.append({"ts": self._old_summary_ts or time.time(), "text": self._old_summary, "level": "更早"})
        entries.sort(key=lambda e: e["ts"], reverse=True)
        return entries


def _ts_to_time(ts: float) -> str:
    """将时间戳转为简短时间标签。"""
    from datetime import datetime
    dt = datetime.fromtimestamp(ts)
    return dt.strftime("%H:%M")
