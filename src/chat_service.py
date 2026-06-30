"""
聊天服务 — 支持用户自定义 API，长期记忆存储与迭代
记忆策略：
  - 显式声明（含"记住/别忘了/我叫/我喜欢"等）→ 立即入库
  - 普通对话关键词 → 追踪频次，高频（>=2次）自动升级为记忆
  - 不记录URL，只记录有意义的内容
记忆来源：
  - chat: 对话提取
  - web: 网络爬取
  - manual: 用户手动添加
  - explicit: 触发词命中
  - freq: 高频关键词升级
"""
import json
import logging
import os
import re
import time

from src.user_data import (
    config_path, memory_path, default_persona_path, get_user_file, PROJECT_ROOT,
)
from src.prompts.base import PromptContext
from src.prompts import state_tone as tone_module
from src.prompts import chat_system, brain_system, activity_summary
from src.api_client import ApiClient, _parse_brain_json

logger = logging.getLogger(__name__)

CONFIG_FILE = config_path()
MEMORY_FILE = memory_path()
MAX_MEMORY_RECENT = 50   # 保留最近轮数
MAX_CONTEXT_MESSAGES = 20
FREQ_THRESHOLD = 2        # 关键词出现几次后升入记忆
MAX_BRAIN_LOG = 80        # 大脑感知日志保留最近条数

# 显式记忆触发词
_EXPLICIT_TRIGGERS = [
    "记住", "别忘了", "我叫", "我是", "我喜欢", "我讨厌",
    "我最喜欢", "我最讨厌", "我住在", "我今年", "我的名字",
]

# 话题提取模式：动词 + 跟随内容（取动词后 2~10 个字）
_TOPIC_PATTERNS = [
    re.compile(p) for p in [
        r"喜欢([^\s，。！？、；：…]{2,10})",
        r"讨厌([^\s，。！？、；：…]{2,10})",
        r"在用([^\s，。！？、；：…]{2,8})",
        r"在玩([^\s，。！？、；：…]{2,8})",
        r"在看([^\s，。！？、；：…]{2,8})",
        r"在学([^\s，。！？、；：…]{2,8})",
        r"喝([^\s，。！？、；：…]{1,6})",
        r"吃([^\s，。！？、；：…]{1,6})",
        r"叫([^\s，。！？、；：…]{1,8})",
        r"用([^\s，。！？、；：…]{2,8})软件",
        r"用([^\s，。！？、；：…]{2,8})工具",
        r"推荐([^\s，。！？、；：…]{2,10})",
    ]
]

# URL 提取（气泡显示用，不写入记忆）
_URL_RE = re.compile(r"https?://\S+", re.IGNORECASE)
_TRAIL  = '.,;:!?\'"），。！？；：、'


def extract_urls(text):
    return [u.rstrip(_TRAIL) for u in _URL_RE.findall(text)]


def _default_config():
    return {"api_url": "", "api_key": "", "model": "", "enabled": False, "no_think": True}


def _load_json(path, default):
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return default() if callable(default) else default


def _save_json(path, data):
    try:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


class ChatService:
    def __init__(self):
        self.config  = _load_json(CONFIG_FILE, _default_config)
        self._memory = _load_json(MEMORY_FILE, self._default_memory)
        self._migrate_memory()
        self._ensure_default_persona()
        # 主动聊天：当日 API 是否成功过
        self._api_confirmed_today = False
        self._api_confirm_date = ""
        # 活动历史存储引用（由 PetWindow 注入）
        self.history_store = None

    @staticmethod
    def _default_memory():
        return {
            "summary":      "",
            "facts":        [],          # 已确认记忆列表 [{text, source, ts, origin?}]
            "recent":       [],          # 近期对话历史
            "kw_freq":      {},          # 候选关键词频次 {word: count}
            "persona_docs": [],          # 人设文档 [{path, name, mtime}]
            "brain_log":    [],          # 大脑感知日志 [{perception, thought, actions, ts}]
        }

    def _migrate_memory(self):
        """兼容旧版记忆格式"""
        for key, val in self._default_memory().items():
            if key not in self._memory:
                self._memory[key] = val
        # 旧版有 urls 字段，清除
        self._memory.pop("urls", None)
        # Migrate old string facts to new dict format
        facts = self._memory.get("facts", [])
        if facts and isinstance(facts[0], str):
            self._memory["facts"] = [
                {"text": f, "source": "chat", "ts": 0} for f in facts
            ]
        # Ensure persona_docs exists
        if "persona_docs" not in self._memory:
            self._memory["persona_docs"] = []

    # ── 首次使用检测 ────────────────────────────────────────
    @property
    def is_first_launch(self) -> bool:
        """首次使用：既没有 API Key，也没有任何聊天历史"""
        return (
            not self.config.get("api_key")
            and not self._memory.get("recent")
        )

    def _ensure_default_persona(self):
        """注册内置角色设定文档，并确保用户编辑可持久保存。

        内置 default_persona.txt 捆绑在 EXE 内部（_MEIPASS 临时目录），
        直接写入该路径会在关闭后丢失。因此首次启动时复制到用户数据目录
        geren/default_persona.txt，后续所有读写都指向这个可写副本。
        """
        import shutil
        # 用户数据目录下的可写副本（geren/default_persona.txt）
        user_dp = get_user_file("default_persona.txt")
        # EXE 内捆绑的只读原件（_MEIPASS/data/default_persona.txt）
        bundled_dp = default_persona_path()

        # 首次启动：将内置文档复制到用户目录
        if not os.path.exists(user_dp) and os.path.exists(bundled_dp):
            try:
                shutil.copy2(bundled_dp, user_dp)
            except Exception:
                pass

        # 实际使用的路径：优先用户目录（可写），回退到内置（只读）
        dp = user_dp if os.path.exists(user_dp) else bundled_dp
        if not os.path.exists(dp):
            return

        docs = self._memory.get("persona_docs", [])
        for d in docs:
            if os.path.basename(d.get("path", "")) == "default_persona.txt":
                # 路径可能指向旧的 _MEIPASS 或用户目录，统一刷新
                if d["path"] != dp:
                    d["path"] = dp
                    d["mtime"] = os.path.getmtime(dp)
                    self._save_memory()
                return
        # 全新注册
        mtime = os.path.getmtime(dp)
        docs.insert(0, {"path": dp, "name": "default_persona.txt", "mtime": mtime})
        self._memory["persona_docs"] = docs
        self._save_memory()

    # ── 配置 ─────────────────────────────────────────────────
    @property
    def enabled(self):
        return bool(
            self.config.get("enabled")
            and self.config.get("api_url")
            and self.config.get("api_key")
        )

    def save_config(self):
        _save_json(CONFIG_FILE, self.config)

    def update_config(self, api_url, api_key, model, no_think=True):
        self.config["api_url"] = api_url.strip().rstrip("/")
        self.config["api_key"] = api_key.strip()
        self.config["model"]   = model.strip()
        self.config["enabled"] = bool(api_url and api_key)
        self.config["no_think"] = bool(no_think)
        self.save_config()

    def _save_memory(self):
        _save_json(MEMORY_FILE, self._memory)

    # ── Prompt 上下文构建 ──────────────────────────────────────
    def _build_prompt_context(self, pet_state=None) -> PromptContext:
        """从当前宠物状态和记忆中组装 PromptContext。"""
        return PromptContext(
            persona_content=self._load_persona_content(),
            pet_name=pet_state.name if pet_state else "桌宠",
            pet_level=pet_state.level if pet_state else 1,
            pet_energy=getattr(pet_state, "energy", 50.0) if pet_state else 50.0,
            pet_happiness=getattr(pet_state, "happiness", 50.0) if pet_state else 50.0,
            pet_playfulness=getattr(pet_state, "playfulness", 50.0) if pet_state else 50.0,
            pet_inspiration=getattr(pet_state, "inspiration", 30.0) if pet_state else 30.0,
            pet_age_days=getattr(pet_state, "age_days", 0.0) if pet_state else 0.0,
            user_nickname=self.get_user_nickname(),
            memory_summary=self._memory.get("summary", ""),
            memory_facts=self._get_last_fact_texts(12),
        )

    def _get_last_fact_texts(self, n: int) -> list[str]:
        """提取最近 N 条记忆事实的纯文本。"""
        facts = self._memory.get("facts", [])
        result = []
        for f in facts[-n:]:
            if isinstance(f, dict):
                result.append(f["text"])
            else:
                result.append(f)
        return result

    # ── API 客户端懒加载 ──────────────────────────────────────
    def _get_api_client(self) -> ApiClient:
        """懒加载 ApiClient，配置变更后重建。"""
        return ApiClient(
            api_url=self.config.get("api_url", ""),
            api_key=self.config.get("api_key", ""),
            model=self.config.get("model", ""),
            no_think=self.config.get("no_think", True),
        )

    # ── System Prompt ─────────────────────────────────────────
    def _build_system_prompt(self, pet_state=None):
        """构建聊天 system prompt（委托至 prompts 包）。"""
        ctx = self._build_prompt_context(pet_state)
        tone = tone_module.build_state_tone(ctx)
        return chat_system.build_chat_system_prompt(ctx, tone)

    def _build_messages(self, user_msg, pet_state=None):
        msgs = [{"role": "system", "content": self._build_system_prompt(pet_state)}]
        for m in self._memory.get("recent", [])[-MAX_CONTEXT_MESSAGES:]:
            msgs.append({"role": m["role"], "content": m["content"]})
        msgs.append({"role": "user", "content": user_msg})
        return msgs

    # ── 连接测试 ──────────────────────────────────────────────
    def test_connection(self, callback=None):
        """轻量连接测试，不写入记忆/对话历史。"""
        if not self.enabled:
            if callback:
                callback(None, "API 未配置，请先填写 API 地址和 Key")
            return

        client = self._get_api_client()
        msgs = [{"role": "user", "content": "hi"}]

        def _on_result(result, error):
            if error:
                callback(None, error)
            else:
                # 确认响应结构正常
                try:
                    result["choices"][0]["message"]["content"]
                    callback(True, None)
                except Exception as e:
                    callback(None, str(e))

        client.dispatch_async(msgs, callback=_on_result,
                              max_tokens=2048, temperature=0.0)

    # ── 聊天 ─────────────────────────────────────────────────
    def chat(self, user_msg, pet_state=None, callback=None):
        if not self.enabled:
            if callback:
                callback(None, "API 未配置，请先在设置中填写 API 信息")
            return

        msgs = self._build_messages(user_msg, pet_state)
        client = self._get_api_client()

        def _on_result(result, error):
            if error:
                err_msg = client.extract_error_detail(Exception(error))
                if "Expecting value" in err_msg or "Expecting" in err_msg:
                    err_msg = f"API 响应解析失败 — 可能是 API 返回了非 JSON 格式的内容。{err_msg}"
                callback(None, f"[{client.build_url()}]\n{err_msg}")
            else:
                reply = result["choices"][0]["message"]["content"].strip()
                self._record(user_msg, reply)
                self._mark_api_ok()
                callback(reply, None)

        client.dispatch_async(msgs, callback=_on_result,
                              max_tokens=2048, temperature=0.8)

    # ── 记忆提取 ─────────────────────────────────────────────
    def _record(self, user_msg, reply):
        recent = self._memory.get("recent", [])
        recent.append({"role": "user",      "content": user_msg, "ts": time.time()})
        recent.append({"role": "assistant", "content": reply,    "ts": time.time()})
        if len(recent) > MAX_MEMORY_RECENT * 2:
            self._summarize_old(recent[:20])
            del recent[:20]
        self._memory["recent"] = recent

        self._process_memory(user_msg)
        self._save_memory()

    def _process_memory(self, user_msg):
        """判断是否将用户消息内容写入记忆"""
        text = user_msg.strip()

        # 1. 显式声明 → 直接入库
        for t in _EXPLICIT_TRIGGERS:
            if t in text:
                self._add_fact(text, source="explicit")
                return

        # 2. 话题提取 → 统计频次，高频升入记忆
        for pat in _TOPIC_PATTERNS:
            m = pat.search(text)
            if m:
                kw = m.group(1).strip()
                if kw:
                    self._track_keyword(kw, context=text)
                    return  # 每条消息只追踪一个关键词

    def _track_keyword(self, kw, context=""):
        freq = self._memory.get("kw_freq", {})
        freq[kw] = freq.get(kw, 0) + 1
        self._memory["kw_freq"] = freq

        if freq[kw] >= FREQ_THRESHOLD:
            # 升级为正式记忆
            fact = context.strip() if context else kw
            self._add_fact(fact, source="freq")
            # 清除频次记录，避免重复升级
            del freq[kw]

    def _add_fact(self, text, source="manual", origin=""):
        facts = self._memory.get("facts", [])
        text = text.strip()
        if not text:
            return
        # Check for duplicate text
        if any(f["text"] == text for f in facts if isinstance(f, dict)):
            return
        entry = {"text": text, "source": source, "ts": time.time()}
        if origin:
            entry["origin"] = origin
        facts.append(entry)
        if len(facts) > 40:
            facts = facts[-40:]
        self._memory["facts"] = facts

    def _summarize_old(self, old_messages):
        texts = []
        for m in old_messages:
            role = "老大" if m["role"] == "user" else "宠物"
            texts.append(f"{role}：{m['content']}")
        old_sum = self._memory.get("summary", "")
        piece   = "；".join(t[:30] for t in texts[:5])
        self._memory["summary"] = (old_sum + "。之后，" + piece if old_sum
                                   else "早期对话摘要：" + piece)
        if len(self._memory["summary"]) > 500:
            self._memory["summary"] = self._memory["summary"][-500:]

    # ── 手动记忆管理 ─────────────────────────────────────────
    def manual_add_fact(self, text):
        """手动添加一条记忆"""
        self._add_fact(text, source="manual")
        self._save_memory()

    def add_web_fact(self, text, origin=""):
        """添加网络爬取的记忆"""
        self._add_fact(text, source="web", origin=origin)
        self._save_memory()

    # ── 大脑感知日志 ──────────────────────────────────────────
    def save_brain_perception(self, perception_text: str, thought: str = "",
                               actions_summary: str = ""):
        """保存一次大脑感知和决策到日志。

        Args:
            perception_text: 发给 LLM 的感知描述
            thought: LLM 的内心想法 (thought 字段)
            actions_summary: 执行的行动摘要（"说话: xxx" / "给3exp" / "睡觉" 等）
        """
        brain_log = self._memory.setdefault("brain_log", [])
        entry = {
            "perception": perception_text,
            "thought": thought,
            "actions": actions_summary,
            "ts": time.time(),
        }
        brain_log.append(entry)
        # 环形缓冲区：只保留最近 MAX_BRAIN_LOG 条
        if len(brain_log) > MAX_BRAIN_LOG:
            self._memory["brain_log"] = brain_log[-MAX_BRAIN_LOG:]
        # 不频繁保存，调用方批量决定（也可每次保存）
        self._save_memory()

    def get_brain_log(self) -> list[dict]:
        """获取大脑感知日志列表（最新在前）。"""
        log = self._memory.get("brain_log", [])
        return list(reversed(log))  # 最新在前

    def clear_brain_log(self):
        """清空大脑感知日志。"""
        self._memory["brain_log"] = []
        self._save_memory()

    def manual_remove_fact(self, index):
        """按下标删除一条记忆"""
        facts = self._memory.get("facts", [])
        if 0 <= index < len(facts):
            facts.pop(index)
            self._memory["facts"] = facts
            self._save_memory()

    def remove_folder(self, source: str, origin: str = ""):
        """
        一键删除整个文件夹内的所有记忆条目。
        对于 web 来源按 origin 匹配；对于 chat/manual 等按 source 匹配。
        """
        facts = self._memory.get("facts", [])
        if source == "web":
            new_facts = [
                f for f in facts
                if not (isinstance(f, dict) and f.get("source") == "web"
                        and f.get("origin", "") == origin)
            ]
        else:
            # chat/explicit/freq 归为一组，manual 归为一组
            if source in ("chat", "explicit", "freq"):
                match_sources = {"chat", "explicit", "freq"}
            else:
                match_sources = {source}
            new_facts = [
                f for f in facts
                if not (isinstance(f, dict) and f.get("source") in match_sources)
            ]
        self._memory["facts"] = new_facts
        self._save_memory()

    def clear_fact_origin(self, index: int):
        """移除指定记忆的 origin 字段，使其脱离文件夹显示"""
        facts = self._memory.get("facts", [])
        if 0 <= index < len(facts) and isinstance(facts[index], dict):
            facts[index].pop("origin", None)
            self._memory["facts"] = facts
            self._save_memory()

    def update_fact_text(self, index, new_text):
        """修改指定记忆的文本内容"""
        facts = self._memory.get("facts", [])
        new_text = new_text.strip()
        if 0 <= index < len(facts) and new_text:
            if isinstance(facts[index], dict):
                facts[index]["text"] = new_text
            else:
                facts[index] = new_text
            self._memory["facts"] = facts
            self._save_memory()

    def rename_folder(self, old_origin, new_origin):
        """重命名文件夹（修改所有匹配 origin 的记忆）"""
        new_origin = new_origin.strip()
        if not new_origin or old_origin == new_origin:
            return
        facts = self._memory.get("facts", [])
        changed = False
        for f in facts:
            if isinstance(f, dict) and f.get("origin") == old_origin:
                f["origin"] = new_origin
                changed = True
        if changed:
            self._memory["facts"] = facts
            self._save_memory()

    def remove_recent_pair(self, pair_index):
        """删除第 pair_index 轮对话（一对 user+assistant），同时清除相关记忆"""
        recent = self._memory.get("recent", [])
        # pair_index 对应 recent 中的 [pair_index*2, pair_index*2+1]
        start = pair_index * 2
        if start < 0 or start >= len(recent):
            return
        # 取出被删除的用户消息，用于清除相关记忆
        user_msg = recent[start]["content"] if start < len(recent) else ""
        # 删除这一对消息
        end = min(start + 2, len(recent))
        del recent[start:end]
        self._memory["recent"] = recent
        # 尝试清除由这条用户消息产生的相关记忆
        if user_msg:
            self._remove_related_facts(user_msg)
        self._save_memory()

    def remove_single_message(self, msg_index):
        """删除 recent 中指定下标的单条消息，若为 user 则同时删除紧随其后的 assistant 回复"""
        recent = self._memory.get("recent", [])
        if msg_index < 0 or msg_index >= len(recent):
            return
        msg = recent[msg_index]
        if msg["role"] == "user":
            # 删除 user + 下一条 assistant（若存在）
            end = msg_index + 2 if (msg_index + 1 < len(recent) and
                                     recent[msg_index + 1]["role"] == "assistant") else msg_index + 1
            user_text = msg["content"]
            del recent[msg_index:end]
            self._remove_related_facts(user_text)
        else:
            # 仅删除 assistant 回复
            del recent[msg_index]
        self._memory["recent"] = recent
        self._save_memory()

    _NICK_PATTERNS = [
        # "叫我X" / "称呼我X" / "喊我X"（最常见）
        re.compile(r"(?:叫我|称呼我|喊我|叫我做|叫我为)\s*(\S{1,8})"),
        # "直接叫X" / "就叫X" / "请叫X"（省略"我"的变体）
        re.compile(r"(?:直接|就|请)叫\s*(\S{1,8})"),
        # "我叫X" / "我的名字是X"
        re.compile(r"(?:我叫|我的名字(?:是|叫))\s*(\S{1,8})"),
    ]
    # 提取后需要排除的无效匹配
    _NICK_EXCLUDE = {"老大", "我", "你", "他", "她", "它", "什么", "啥",
                     "你的", "他的", "她的", "我的"}

    def get_user_nickname(self) -> str:
        """
        从记忆和对话中提取用户希望被称呼的名字。
        优先扫描 facts，再扫描 recent 对话。
        未找到则返回 '老大'。
        """
        for f in reversed(self._memory.get("facts", [])):
            text = f["text"] if isinstance(f, dict) else f
            name = self._extract_nick(text)
            if name:
                return name
        for m in reversed(self._memory.get("recent", [])):
            if m.get("role") != "user":
                continue
            name = self._extract_nick(m["content"])
            if name:
                return name
        return "老大"

    def _extract_nick(self, text: str) -> str | None:
        for pat in self._NICK_PATTERNS:
            m = pat.search(text)
            if m:
                name = m.group(1).rstrip("，。！,. 吧呢啊哦呀")
                if name and name not in self._NICK_EXCLUDE:
                    return name
        return None

    def _remove_related_facts(self, user_msg):
        """移除与指定用户消息高度相关的记忆条目"""
        facts = self._memory.get("facts", [])
        if not facts or not user_msg:
            return
        # 提取用户消息中的关键词片段（取前60字符作为匹配依据）
        snippet = user_msg.strip()[:60]
        # 移除 source=="chat" 或 "explicit" 且文本与用户消息高度重合的记忆
        new_facts = []
        for f in facts:
            if not isinstance(f, dict):
                new_facts.append(f)
                continue
            if f.get("source") in ("chat", "explicit", "freq"):
                # 若记忆文本包含用户消息片段，或用户消息包含记忆文本，视为相关
                ft = f.get("text", "")
                if snippet in ft or ft in user_msg:
                    continue  # 移除
            new_facts.append(f)
        self._memory["facts"] = new_facts

    def get_facts(self):
        """返回记忆列表（dict格式）"""
        return list(self._memory.get("facts", []))

    def get_facts_text(self):
        """返回记忆的纯文本列表（向后兼容）"""
        facts = self._memory.get("facts", [])
        result = []
        for f in facts:
            if isinstance(f, dict):
                result.append(f["text"])
            else:
                result.append(f)
        return result

    # ── Persona 文档管理 ───────────────────────────────────────
    def add_persona_doc(self, file_path):
        """注册一个 txt/pdf 文件为人设文档"""
        docs = self._memory.get("persona_docs", [])
        file_path = os.path.abspath(file_path)
        # 避免重复添加同一路径
        if any(d["path"] == file_path for d in docs):
            return
        mtime = os.path.getmtime(file_path) if os.path.exists(file_path) else 0.0
        docs.append({
            "path": file_path,
            "name": os.path.basename(file_path),
            "mtime": mtime,
        })
        self._memory["persona_docs"] = docs
        self._save_memory()

    def remove_persona_doc(self, index):
        """按下标移除一个人设文档"""
        docs = self._memory.get("persona_docs", [])
        if 0 <= index < len(docs):
            docs.pop(index)
            self._memory["persona_docs"] = docs
            self._save_memory()

    def get_persona_docs(self):
        """返回人设文档列表"""
        return list(self._memory.get("persona_docs", []))

    def _load_persona_content(self):
        """读取所有注册的人设文档，返回合并文本"""
        docs = self._memory.get("persona_docs", [])
        if not docs:
            return ""
        parts = []
        for doc in docs:
            path = doc.get("path", "")
            if not os.path.exists(path):
                continue
            # Update mtime if changed
            current_mtime = os.path.getmtime(path)
            if current_mtime != doc.get("mtime"):
                doc["mtime"] = current_mtime
            ext = os.path.splitext(path)[1].lower()
            if ext == ".txt":
                try:
                    with open(path, "r", encoding="utf-8") as f:
                        content = f.read().strip()
                    if content:
                        parts.append(f"[人设文档: {doc['name']}]\n{content}")
                except Exception:
                    pass
            elif ext == ".pdf":
                # PDF支持需要额外库（如 PyPDF2/pdfplumber），暂时跳过
                parts.append(f"[人设文档: {doc['name']}]（PDF文件，需要额外库解析）")
        return "\n\n".join(parts)

    def sync_persona_docs(self):
        """检查所有人设文档的修改时间变化"""
        docs = self._memory.get("persona_docs", [])
        results = []
        for doc in docs:
            path = doc.get("path", "")
            if not os.path.exists(path):
                results.append({"name": doc.get("name", ""), "status": "missing"})
                continue
            current_mtime = os.path.getmtime(path)
            if current_mtime != doc.get("mtime"):
                doc["mtime"] = current_mtime
                results.append({"name": doc["name"], "status": "modified"})
            else:
                results.append({"name": doc["name"], "status": "synced"})
        self._memory["persona_docs"] = docs
        self._save_memory()
        return results

    # ── 信息查询 ─────────────────────────────────────────────
    def get_memory_info(self):
        facts = self._memory.get("facts", [])
        return {
            "facts_count":  len(facts),
            "chat_count":   sum(1 for f in facts if isinstance(f, dict) and f.get("source") in ("chat", "explicit", "freq")),
            "web_count":    sum(1 for f in facts if isinstance(f, dict) and f.get("source") == "web"),
            "manual_count": sum(1 for f in facts if isinstance(f, dict) and f.get("source") == "manual"),
            "brain_count":  len(self._memory.get("brain_log", [])),
            "doc_count":    len(self._memory.get("persona_docs", [])),
            "recent_count": len(self._memory.get("recent", [])),
            "pending_kw":   len(self._memory.get("kw_freq", {})),
            "has_summary":  bool(self._memory.get("summary")),
        }

    def clear_memory(self):
        """清除记忆，但保留人设文档（用户显式导入的）"""
        saved_docs = self._memory.get("persona_docs", [])
        self._memory = self._default_memory()
        self._memory["persona_docs"] = saved_docs
        self._save_memory()

    # ── 主动聊天 ─────────────────────────────────────────────
    def _mark_api_ok(self):
        """标记当日 API 已成功（首次对话正常回复后调用）"""
        from datetime import date
        today = date.today().isoformat()
        self._api_confirmed_today = True
        self._api_confirm_date = today

    @property
    def api_ready_today(self) -> bool:
        """当日是否已有过成功的 API 调用"""
        from datetime import date
        if self._api_confirm_date != date.today().isoformat():
            self._api_confirmed_today = False
        return self._api_confirmed_today and self.enabled

    # ── 大脑思考（感知 → 决策）───────────────────────────────────
    def brain_tick(self, perception_text: str, pet_state=None, callback=None):
        """将感知描述发送给 LLM，让 LLM 自主决定做什么。

        Args:
            perception_text: 感知快照的自然语言描述（~150 中文字符）
            pet_state: PetState 实例，用于构建系统提示
            callback: fn(decision: dict | None, error: str | None)
        """
        if not self.enabled:
            if callback:
                callback(None, "API 未配置")
            return

        # 构建 prompt（委托至 prompts 包）
        ctx = self._build_prompt_context(pet_state)
        tone = tone_module.build_state_tone(ctx)
        system_prompt = brain_system.build_brain_system_prompt(ctx, tone)

        user_msg = (
            f"【你感知到的信息】\n{perception_text}\n\n"
            "根据以上信息，决定要说什么，然后输出一行 JSON。"
        )
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_msg},
        ]

        client = self._get_api_client()

        def _on_result(result, error):
            if error:
                callback(None, str(error))
                return

            # 检查响应结构
            if "choices" not in result or len(result["choices"]) == 0:
                callback(None, "API 响应格式错误：缺少 choices")
                return

            choice = result["choices"][0]
            if "message" not in choice:
                callback(None, "API 响应格式错误：缺少 message")
                return

            reply = choice["message"].get("content", "")
            finish_reason = choice.get("finish_reason", "")

            if not reply or not reply.strip():
                callback(None, "LLM 返回空内容")
                return

            if finish_reason == "length" and (not reply or not reply.strip()):
                pass  # 警告被截断，但不影响继续

            reply = reply.strip()

            # 解析 JSON 决策
            decision = _parse_brain_json(reply)
            self._mark_api_ok()
            callback(decision, None)

        client.dispatch_async(messages, callback=_on_result,
                              max_tokens=2048, temperature=0.8)

    # ── 活动总结（将缓冲事件压缩为自然语言）─────────────────────
    def summarize_activity(self, events_text: str, callback=None):
        """将 ActivityBuffer 缓冲的事件文本送给 LLM，压缩成一段简短总结。"""
        if not self.enabled:
            if callback:
                callback(None, "API 未配置")
            return

        msgs = [
            {"role": "system", "content": activity_summary.SUMMARY_SYSTEM},
            {"role": "user",
             "content": activity_summary.build_summary_user_message(events_text)},
        ]

        def _on_result(result, error):
            if error:
                callback(None, error)
            else:
                summary = result["choices"][0]["message"]["content"].strip()
                self._mark_api_ok()
                callback(summary, None)

        self._get_api_client().dispatch_async(msgs, callback=_on_result,
                                              max_tokens=2048, temperature=0.5)

    def compact_history(self, entries_text: str, callback=None):
        """将多段历史条目再压缩为一段。"""
        if not self.enabled:
            if callback:
                callback(None, "API 未配置")
            return

        msgs = [
            {"role": "system", "content": activity_summary.COMPACT_SYSTEM},
            {"role": "user",
             "content": activity_summary.build_compact_user_message(entries_text)},
        ]

        def _on_result(result, error):
            if error:
                callback(None, error)
            else:
                compacted = result["choices"][0]["message"]["content"].strip()
                self._mark_api_ok()
                callback(compacted, None)

        self._get_api_client().dispatch_async(msgs, callback=_on_result,
                                              max_tokens=1024, temperature=0.5)

