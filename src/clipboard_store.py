"""
剪贴板历史持久化 —— 独立文件 geren/clipboard_history.json。
遵循项目标准防御式 JSON 读写模式。
"""
import json
import os
from src.user_data import clipboard_path

MAX_ITEMS = 50
MAX_TEXT_LEN = 2000


def load_clipboard_history() -> list[dict]:
    """加载剪贴板历史。文件不存在/损坏/格式错误均返回 []。"""
    path = clipboard_path()
    if not os.path.exists(path):
        return []
    try:
        with open(path, "r", encoding="utf-8") as f:
            raw = json.load(f)
    except Exception:
        return []
    if not isinstance(raw, list):
        return []

    out = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        tid = item.get("id", "")
        text = item.get("text", "")
        ts = item.get("ts", 0)
        pinned = item.get("pinned", False)
        if not isinstance(tid, str) or not isinstance(text, str):
            continue
        if not text or not isinstance(ts, (int, float)) or ts <= 0:
            continue
        if not isinstance(pinned, bool):
            pinned = False
        text = text[:MAX_TEXT_LEN]
        out.append({"id": tid, "text": text, "ts": float(ts), "pinned": pinned})

    return out[:MAX_ITEMS]


def save_clipboard_history(items: list[dict]) -> None:
    """保存剪贴板历史。截断至 MAX_ITEMS，只写出已知字段，静默失败。"""
    data = []
    for item in items[:MAX_ITEMS]:
        data.append({
            "id": item.get("id", ""),
            "text": item.get("text", "")[:MAX_TEXT_LEN],
            "ts": item.get("ts", 0),
            "pinned": bool(item.get("pinned", False)),
        })

    try:
        with open(clipboard_path(), "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except Exception:
        pass
