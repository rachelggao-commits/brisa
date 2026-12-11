#!/usr/bin/env python3
"""AVI 语音输入 · macOS 独立单机版（BYOK 自带密钥 · 100% 直连火山引擎与可选 DeepSeek · 零中转）。

核心特性：
  - 语音与文字 100% 直连你自己的火山引擎账号（与可选的 DeepSeek 账号），绝不经过任何第三方中转；
  - 内置全行业垂直词库（科技/半导体/摄像头模组/消费/金融/营销/宏观/编程/方言）与口语实时改字；
  - 极速直连 + 7.5s 火山通道预热池 + 并行抢跑开麦 + 60ms 极速发包；
  - 按需开麦 + 180ms 预缓冲防丢首字 + 戴蓝牙耳机自动借机身麦 + Air 同款 480 耳语增益；
  - 底部悬浮黑框 + 全程统一真金五柱声脉圆 Logo + 最近 5 条纯内存历史 + 4 键零冲突切换。
"""

from __future__ import annotations

import array
import contextlib
import ctypes
import gzip
import hashlib
import json
import math
import os
import queue
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import uuid

import requests
import sounddevice as sd
from websockets.sync.client import connect as ws_connect

APP_NAME = "Brisa"
APP_DISPLAY_NAME = "Brisa 微风"
APP_VERSION = "1.5.13"
MARKET_VOCAB_CACHE_PATH = os.path.expanduser("~/.brisa_market_vocab.json")
MARKET_VOCAB_URLS = (
    "https://cdn.jsdelivr.net/gh/rachelggao-commits/brisa@main/market_vocab.json",
    "https://rachelggao-commits.github.io/brisa/market_vocab.json",
)
DEFAULT_UPDATE_MANIFEST_URLS = (
    "https://cdn.jsdelivr.net/gh/rachelggao-commits/brisa@main/manifest.json",
    "https://rachelggao-commits.github.io/brisa/manifest.json",
)
DEFAULT_UPDATE_MANIFEST_URL = DEFAULT_UPDATE_MANIFEST_URLS[0]
APP_DIR = os.path.dirname(os.path.abspath(__file__))
if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)

CONFIG_PATH = os.path.expanduser("~/.avi_standalone_config.json")
ICON_PNG_PATH = (
    os.path.join(APP_DIR, "brisa_app_icon.png")
    if os.path.exists(os.path.join(APP_DIR, "brisa_app_icon.png"))
    else os.path.join(APP_DIR, "avi_app_icon.png")
)
LAUNCH_AGENT_LABEL = "com.alchemore.avi.standalone"
LAUNCH_AGENT_PATH = os.path.expanduser(f"~/Library/LaunchAgents/{LAUNCH_AGENT_LABEL}.plist")

VOLC_STREAM_URL = "wss://openspeech.bytedance.com/api/v3/sauc/bigmodel_async"
VOLC_FALLBACK_URL = "wss://openspeech.bytedance.com/api/v3/sauc/bigmodel"
VOLC_RESOURCE_ID = "volc.seedasr.sauc.duration"
VOLC_RESOURCE_CANDIDATES = (
    "volc.seedasr.sauc.duration",
    "volc.bigasr.sauc.duration",
    "volc.seedasr.sauc.concurrent",
    "volc.bigasr.sauc.concurrent",
)
DEEPSEEK_DEFAULT_BASE = "https://api.deepseek.com"
DEEPSEEK_DEFAULT_MODEL = "deepseek-chat"

SAMPLE_RATE = 16000
BLOCK_SAMPLES = 480  # 30ms

_BT_HINTS = (
    "airpods", "beats", "bluetooth", "蓝牙", "hands-free",
    "wh-1000", "wf-1000", "bose", "quietcomfort", "freebuds", "buds", "headset",
)
_BUILTIN_HINTS = ("macbook", "内置", "built-in", "imac", "mac mini", "mac studio")

PTT_KEYS = [
    ("opt_r", "右 Option ⌥（零冲突推荐）", "右 Option ⌥"),
    ("cmd_r", "右 Command ⌘（拇指顺手）", "右 Command ⌘"),
    ("ctrl_r", "右 Control ⌃", "右 Control ⌃"),
    ("fn", "Fn 地球键", "Fn 键"),
]
PTT_KEY_LABELS = {code: short for code, _, short in PTT_KEYS}

TRIGGER_MODES = [
    ("hold", "按住说话（松手出字 · 连按两下可锁定）", "按住说话"),
    ("toggle", "单击持续输入（按一下开始 · 再按一下结束）", "单击持续输入"),
]
TRIGGER_MODE_LABELS = {code: short for code, _, short in TRIGGER_MODES}

DOMAINS = [
    ("auto", "智能自适应（本地自动越用越懂你 · 推荐）"),
    ("general", "通用融合（全行业 + 生活 + 方言）"),
    ("camera_optics", "摄像头模组 / 光学成像"),
    ("finance_marketing", "金融市场营销 / 渠道财富"),
    ("tech_finance", "科技硬件 / 半导体 / 投研"),
    ("dev", "AI 编程 / 软件开发"),
]

POLISH_MODES = [
    ("smart", "智能极速（推荐：短句 0ms 秒出，长句/轻声润色）"),
    ("fast", "纯极速 0 等待（纯规则 + 垂直词库）"),
    ("always", "逐句深度润色（需填写 DeepSeek Key）"),
]

MIC_POLICIES = [
    ("auto", "智能护航（戴蓝牙耳机自动借机身麦 · 推荐）"),
    ("builtin", "始终使用 Mac 机身麦"),
    ("system", "始终跟随系统默认麦"),
]
MIC_POLICY_KEYS = {code for code, _ in MIC_POLICIES}

AUDIO_PROFILES = {
    "builtin_mic": {
        "target_rms": 2200.0,
        "max_gain": 10.0,
        "min_gate": 18.0,
        "gate_mult": 1.25,
        "hangover_frames": 16,
    },
    "headset_bt": {
        "target_rms": 2600.0,
        "max_gain": 5.0,
        "min_gate": 24.0,
        "gate_mult": 1.35,
        "hangover_frames": 14,
    },
}

# ── 全场景种子热词 + 分行业本地自适应调度（100% 通用，零隐私）──
UNIFIED_SEED_HOTWORDS: tuple[str, ...] = (
    "DeepSeek", "Claude", "ChatGPT", "Gemini", "OpenAI", "Cursor", "VS Code",
    "MacBook", "AirDrop", "iPhone", "iOS", "macOS", "Windows", "Wi-Fi",
    "CapEx", "EBITDA", "YoY", "QoQ", "PE", "PB", "ROE", "EPS", "ROI", "GMV",
    "GPU", "HBM", "CoWoS", "CMOS", "CIS", "VCM", "OIS", "潜望式",
)

DOMAIN_HOTWORDS: dict[str, tuple[str, ...]] = {
    "camera_optics": (
        "CCM", "CIS", "VCM", "OIS", "AF", "PDAF", "COB", "CSP", "潜望式", "玻塑混合",
        "大底传感器", "光学防抖", "马达", "滤光片", "IRCF", "AA对焦", "良率", "模组厂",
    ),
    "finance_marketing": (
        "AUM", "私行", "代销", "保有量", "高净值", "公募", "私募", "固收+", "ETF",
        "转化率", "客群", "路演", "投顾", "申购", "赎回", "净值", "费率", "渠道",
    ),
    "tech_finance": (
        "英伟达", "台积电", "阿斯麦", "博通", "CoWoS", "HBM", "CPO", "光模块",
        "算力", "推理", "资本开支", "毛利率", "指引", "超预期", "业绩会", "估值",
    ),
    "dev": (
        "Git", "GitHub", "PR", "Commit", "API", "WebSocket", "Docker", "Kubernetes",
        "Python", "TypeScript", "Next.js", "PostgreSQL", "Redis", "Prompt", "Agent", "MCP",
    ),
}

DOMAIN_KEYWORDS: dict[str, tuple[str, ...]] = {
    "camera_optics": ("模组", "摄像头", "光学", "镜头", "传感器", "cis", "vcm", "ois", "潜望", "马达", "像素", "对焦"),
    "finance_marketing": ("营销", "客户", "渠道", "私行", "理财", "代销", "基金", "投顾", "路演", "aum", "转化", "获客"),
    "tech_finance": ("芯片", "算力", "英伟达", "台积电", "财报", "毛利", "估值", "capex", "半导体", "光模块", "业绩"),
    "dev": ("代码", "接口", "报错", "部署", "分支", "数据库", "前端", "后端", "api", "git", "python", "bug"),
}

STATE: dict = {
    "volc_app_id": "",
    "volc_access_token": "",
    "volc_resource_id": VOLC_RESOURCE_ID,
    "deepseek_api_key": "",
    "deepseek_base_url": DEEPSEEK_DEFAULT_BASE,
    "deepseek_model": DEEPSEEK_DEFAULT_MODEL,
    "domain": "auto",
    "polish": "smart",
    "ptt_key": "opt_r",
    "toggle_key": "fn",
    "trigger_mode": "hold",
    "punctuation_mode": "all",
    "spacing_mode": "keep",
    "undo_restore_raw": True,
    "auto_learn_edits": True,
    "mic_policy": "auto",
    "mic_devices": [],
    "last_raw_text": "",
    "last_final_text": "",
    "domain_scores": {},
    "recording": False,
    "locked": False,
    "acc_ok": False,
    "mic_name": "默认麦克风",
    "routed_builtin_for_hifi": False,
    "recent_texts": [],
    "topics": [],
    "custom_words": [],
    "onboarding_done": False,
}

for _k in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
    os.environ.pop(_k, None)
HTTP = requests.Session()
HTTP.trust_env = False

_overlay = None
_ui_refresh = None


# ── 配置持久化（仅存本机 ~/.avi_standalone_config.json，chmod 600）──
def load_config() -> None:
    if not os.path.exists(CONFIG_PATH):
        return
    try:
        with open(CONFIG_PATH, encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            return
        for k in (
            "volc_app_id",
            "volc_access_token",
            "volc_resource_id",
            "deepseek_api_key",
            "deepseek_base_url",
            "deepseek_model",
        ):
            if data.get(k):
                STATE[k] = str(data[k]).strip()
        if data.get("domain") in {c for c, _ in DOMAINS}:
            STATE["domain"] = str(data["domain"])
        if data.get("polish") in {c for c, _ in POLISH_MODES}:
            STATE["polish"] = str(data["polish"])
        if data.get("ptt_key") in PTT_KEY_LABELS:
            STATE["ptt_key"] = str(data["ptt_key"])
        if data.get("toggle_key") in PTT_KEY_LABELS or data.get("toggle_key") == "off":
            tk = str(data["toggle_key"])
            STATE["toggle_key"] = "off" if (tk != "off" and tk == STATE["ptt_key"]) else tk
        if data.get("trigger_mode") in TRIGGER_MODE_LABELS:
            STATE["trigger_mode"] = str(data["trigger_mode"])
        if data.get("punctuation_mode") in ("all", "no_trailing", "none"):
            STATE["punctuation_mode"] = str(data["punctuation_mode"])
        if data.get("spacing_mode") in ("auto", "none", "keep"):
            STATE["spacing_mode"] = str(data["spacing_mode"])
        if "undo_restore_raw" in data:
            STATE["undo_restore_raw"] = bool(data.get("undo_restore_raw"))
        if "auto_learn_edits" in data:
            STATE["auto_learn_edits"] = bool(data.get("auto_learn_edits"))
        mp = str(data.get("mic_policy") or "")
        if mp in MIC_POLICY_KEYS or mp.startswith("device:"):
            STATE["mic_policy"] = mp
        if isinstance(data.get("domain_scores"), dict):
            STATE["domain_scores"] = {
                str(k): int(v) for k, v in data["domain_scores"].items() if k in DOMAIN_HOTWORDS
            }
        if isinstance(data.get("topics"), list):
            STATE["topics"] = [str(x).strip() for x in data["topics"] if str(x).strip()]
        if isinstance(data.get("custom_words"), list):
            STATE["custom_words"] = [str(x).strip() for x in data["custom_words"] if str(x).strip()][:40]
        if "onboarding_done" in data:
            STATE["onboarding_done"] = bool(data.get("onboarding_done"))
    except Exception:
        pass


def save_config() -> None:
    payload = {
        "volc_app_id": STATE["volc_app_id"],
        "volc_access_token": STATE["volc_access_token"],
        "volc_resource_id": STATE["volc_resource_id"] or VOLC_RESOURCE_ID,
        "deepseek_api_key": STATE["deepseek_api_key"],
        "deepseek_base_url": STATE["deepseek_base_url"] or DEEPSEEK_DEFAULT_BASE,
        "deepseek_model": STATE["deepseek_model"] or DEEPSEEK_DEFAULT_MODEL,
        "domain": STATE["domain"],
        "polish": STATE["polish"],
        "ptt_key": STATE["ptt_key"],
        "toggle_key": STATE.get("toggle_key") or "off",
        "trigger_mode": STATE.get("trigger_mode") or "hold",
        "punctuation_mode": STATE.get("punctuation_mode") or "all",
        "spacing_mode": STATE.get("spacing_mode") or "keep",
        "undo_restore_raw": bool(STATE.get("undo_restore_raw", True)),
        "auto_learn_edits": bool(STATE.get("auto_learn_edits", True)),
        "mic_policy": STATE["mic_policy"],
        "domain_scores": STATE.get("domain_scores") or {},
        "topics": list(STATE.get("topics") or []),
        "custom_words": list(STATE.get("custom_words") or []),
        "onboarding_done": bool(STATE.get("onboarding_done", False)),
    }
    tmp = CONFIG_PATH + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    os.replace(tmp, CONFIG_PATH)


def has_volc_credentials() -> bool:
    return bool(STATE.get("volc_app_id") and STATE.get("volc_access_token"))


def _update_local_domain_scores(text: str) -> None:
    low = (text or "").lower()
    if len(low) < 4:
        return
    scores = dict(STATE.get("domain_scores") or {})
    changed = False
    for dom, kws in DOMAIN_KEYWORDS.items():
        hits = sum(1 for kw in kws if kw in low)
        if hits:
            scores[dom] = min(9999, int(scores.get(dom, 0)) + hits)
            changed = True
    if changed:
        STATE["domain_scores"] = scores
        with contextlib.suppress(Exception):
            save_config()


def _get_persona_summary() -> dict:
    try:
        from avi import onboarding_ui

        return onboarding_ui.build_persona_summary(
            list(STATE.get("topics") or []),
            list(STATE.get("custom_words") or []),
        )
    except Exception:
        return {"hotwords": list(STATE.get("custom_words") or []), "prompt_hint": "", "persona_title": "", "unlocked_count": 0}


_market_vocab_cache: dict = {"hotwords": [], "llm_context_terms": [], "casing_terms": {}, "updated_at": ""}


def load_market_vocab_cache(path: str = MARKET_VOCAB_CACHE_PATH) -> dict:
    """加载本机缓存的公开市场滚动新词包（0 延迟读取）。"""
    global _market_vocab_cache
    if os.path.exists(path):
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                _market_vocab_cache = {
                    "hotwords": [str(x).strip() for x in (data.get("hotwords") or []) if str(x).strip()][:24],
                    "llm_context_terms": [str(x).strip() for x in (data.get("llm_context_terms") or []) if str(x).strip()][:50],
                    "casing_terms": {
                        str(k).strip().lower(): str(v).strip()
                        for k, v in (data.get("casing_terms") or {}).items()
                        if str(k).strip() and str(v).strip()
                    },
                    "updated_at": str(data.get("updated_at") or ""),
                }
        except Exception:
            pass
    return _market_vocab_cache


def sync_market_vocab_once(urls: tuple[str, ...] = MARKET_VOCAB_URLS, path: str = MARKET_VOCAB_CACHE_PATH) -> bool:
    """从公开 CDN / GitHub Pages 静默拉取最新公开市场新词包（零隐私外发）。"""
    global _market_vocab_cache
    for u in urls:
        try:
            r = HTTP.get(u, timeout=6.0)
            if not r.ok:
                continue
            data = r.json()
            if not isinstance(data, dict) or not isinstance(data.get("hotwords"), list):
                continue
            cleaned = {
                "schema_version": 1,
                "updated_at": str(data.get("updated_at") or ""),
                "hotwords": [str(x).strip() for x in data.get("hotwords", []) if str(x).strip()][:24],
                "llm_context_terms": [str(x).strip() for x in (data.get("llm_context_terms") or data.get("hotwords", [])) if str(x).strip()][:50],
                "casing_terms": {
                    str(k).strip().lower(): str(v).strip()
                    for k, v in (data.get("casing_terms") or {}).items()
                    if str(k).strip() and str(v).strip()
                },
            }
            tmp = path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(cleaned, f, ensure_ascii=False, indent=2)
            os.replace(tmp, path)
            _market_vocab_cache = cleaned
            return True
        except Exception:
            continue
    return False


def _market_vocab_sync_loop() -> None:
    load_market_vocab_cache()
    time.sleep(6.0)
    while True:
        try:
            need = True
            if os.path.exists(MARKET_VOCAB_CACHE_PATH):
                age = time.time() - os.path.getmtime(MARKET_VOCAB_CACHE_PATH)
                need = age >= 12 * 3600
            if need:
                sync_market_vocab_once()
        except Exception:
            pass
        time.sleep(3600)


_standalone_learn_store = None
_standalone_edit_observer = None


def _get_standalone_learner():
    global _standalone_learn_store, _standalone_edit_observer
    if _standalone_learn_store is None:
        try:
            from pathlib import Path
            from avi import edit_learner as _el

            _standalone_learn_store = _el.LearnedCorrectionsStore(
                Path(os.path.expanduser("~/.brisa_learned_corrections.json"))
            )
            _standalone_edit_observer = _el.UserEditObserver(
                _standalone_learn_store,
                on_learned=lambda w, r: _overlay_flash(f"[ok] 已学会：{w} → {r}（偏好设置可撤销）", sec=2.8),
                is_enabled=lambda: bool(STATE.get("auto_learn_edits", True)),
            )
        except Exception:
            return None, None
    return _standalone_learn_store, _standalone_edit_observer


def build_hotwords_context_json() -> str:
    dom = STATE.get("domain") or "auto"
    persona = _get_persona_summary()
    boost: list[str] = list(persona.get("hotwords") or [])
    lstore, _ = _get_standalone_learner()
    learned_hw = lstore.get_hotwords(limit=8) if lstore is not None else []
    market_hw = list((_market_vocab_cache or {}).get("hotwords") or [])[:16]
    if dom == "auto":
        scores = STATE.get("domain_scores") or {}
        top_doms = sorted(
            ((k, int(v)) for k, v in scores.items() if k in DOMAIN_HOTWORDS and int(v) > 0),
            key=lambda kv: kv[1],
            reverse=True,
        )[:2]
        for dk, _ in top_doms:
            boost.extend(DOMAIN_HOTWORDS[dk][:6])
    elif dom in DOMAIN_HOTWORDS:
        boost.extend(DOMAIN_HOTWORDS[dom])

    merged: list[str] = []
    seen: set[str] = set()
    for w in learned_hw + boost + market_hw + list(UNIFIED_SEED_HOTWORDS):
        wc = w.strip()
        k = wc.lower()
        if wc and k not in seen and len(merged) < 60:
            seen.add(k)
            merged.append(wc)
    return json.dumps({"hotwords": [{"word": w} for w in merged[:38]]}, ensure_ascii=False)


# ── 本地文本清洗：垂直词典 + 口语实时改字 + 去口吃 + 可选 DeepSeek 润色 ──
_FILLER_RE = re.compile(r"(?:^|(?<=[，,。.！？!\?\s]))(?:呃+|嗯+|那个+|就是说|然后呢|怎么说呢)[，,、\s]*")
_EXPLICIT_TAIL_SEND_RE = re.compile(r"[，,。.！!？?\s]*(?:直接发送|立即发送)[。.！!？?\s]*$")
_SOLO_SEND_RE = re.compile(r"^[\s，,。.！!？?]*(?:发送|直接发送|立即发送)[\s，,。.！!？?]*$")
_INLINE_EXACT_EDIT_RE = re.compile(
    r"[，,。.！!？?\s]*(?:不对|不是|说错了|改一下|把前面|前面那个|刚才那个)?[，,、\s]*"
    r"把?([^\s，,。.！!？?]{1,12}?)(?:改成|改为|换成|应该是|不是这个应该是)([^\s，,。.！!？?]{1,16})[。.！!？?\s]*$"
)
_INLINE_DEL_LAST_RE = re.compile(
    r"[，,。.！!？?\s]*(?:把?(?:最后|刚才|前面)(?:那|这一?)?(?:一句|句话|几个字|词)删掉|删掉最后一句|刚才那句不要了)[。.！!？?\s]*$"
)
_SELF_CORR_HINT_RE = re.compile(r"(?:不对|不是|说错了|应该是|重说|改成|删掉刚才|不要刚才)")
_HAS_CN_RE = re.compile(r"[\u4e00-\u9fff]")
_HAS_EN_RE = re.compile(r"[A-Za-z]")


def apply_inline_voice_edits(text: str) -> tuple[str, bool]:
    s = (text or "").strip()
    if not s:
        return s, False
    m_del = _INLINE_DEL_LAST_RE.search(s)
    if m_del and m_del.start() > 0:
        prefix = s[: m_del.start()].rstrip("，,。.！!？? ")
        parts = re.split(r"[，,。.！!？?]+", prefix)
        parts = [p for p in parts if p.strip()]
        if len(parts) >= 2:
            return "，".join(parts[:-1]) + "。", False
        return "", False

    m_rep = _INLINE_EXACT_EDIT_RE.search(s)
    if m_rep and m_rep.start() > 0:
        old_w = m_rep.group(1).strip()
        new_w = m_rep.group(2).strip()
        prefix = s[: m_rep.start()].rstrip("，,。.！!？? ")
        if old_w and new_w and old_w != new_w:
            idx = prefix.rfind(old_w)
            if idx < 0 and any("a" <= c.lower() <= "z" for c in old_w):
                idx = prefix.lower().rfind(old_w.lower())
            if idx >= 0:
                replaced = prefix[:idx] + new_w + prefix[idx + len(old_w) :]
                if bool(STATE.get("auto_learn_edits", True)):
                    lstore, _ = _get_standalone_learner()
                    if lstore is not None:
                        lstore.observe_pair(old_w, new_w, source="voice_edit", force_auto=True)
                return replaced.strip(), False
            return s, True
    return s, bool(_SELF_CORR_HINT_RE.search(s))


def extract_send_command(text: str) -> tuple[str, bool]:
    s = (text or "").strip()
    if not s:
        return "", False
    if _SOLO_SEND_RE.match(s):
        return "", True
    if _EXPLICIT_TAIL_SEND_RE.search(s):
        body = _EXPLICIT_TAIL_SEND_RE.sub("", s).strip()
        return body, True
    return s, False


def _apply_vertical_dictionary(text: str, mode: str) -> str:
    try:
        from avi.dictionary import apply_dictionary

        return apply_dictionary(text, mode=mode)
    except Exception:
        return text


def clean_local_text(
    raw_text: str,
    *,
    polish_mode: str = "smart",
    audio_profile: str = "builtin_mic",
) -> tuple[str, bool]:
    """本地规则+垂直词典清洗；若用户填写了自己的 DeepSeek Key 且触发条件满足，则直连 DeepSeek 润色。"""
    s = (raw_text or "").strip()
    if not s:
        return "", False
    s, needs_edit_llm = apply_inline_voice_edits(s)
    if not s:
        return "", False
    s = _FILLER_RE.sub("", s).strip()
    dict_mode = "dev" if STATE.get("domain") == "dev" else "finance"
    s = _apply_vertical_dictionary(s, mode=dict_mode)
    # 同步本机无感手改学会的纠错对与英文规范
    lstore, _ = _get_standalone_learner()
    if lstore is not None:
        for lw, lr in sorted(lstore.get_replacements().items(), key=lambda kv: len(kv[0]), reverse=True):
            if lw in s:
                s = s.replace(lw, lr)
        for low_k, canon_v in lstore.get_casing_terms().items():
            if low_k in s.lower():
                s = re.sub(rf"(?<![A-Za-z0-9_]){re.escape(low_k)}(?![A-Za-z0-9_])", canon_v, s, flags=re.IGNORECASE)
    # 同步公开市场每日滚动英文大小写规范
    mkt_casing = (_market_vocab_cache or {}).get("casing_terms") or {}
    if mkt_casing:
        for low_k, canon_v in mkt_casing.items():
            if low_k in s.lower():
                s = re.sub(rf"(?<![A-Za-z0-9_]){re.escape(low_k)}(?![A-Za-z0-9_])", canon_v, s, flags=re.IGNORECASE)
    s = re.sub(r"([\u4e00-\u9fff])([A-Za-z0-9])", r"\1 \2", s)
    s = re.sub(r"([A-Za-z0-9])([\u4e00-\u9fff])", r"\1 \2", s)

    api_key = (STATE.get("deepseek_api_key") or "").strip()
    if not api_key or polish_mode == "fast" or len(s) < 5:
        return s, False

    if audio_profile == "builtin_whisper":
        limit = 32
    elif audio_profile == "headset_bt":
        limit = 52
    else:
        limit = 85
    has_cn_en = len(s) >= 18 and bool(_HAS_CN_RE.search(s)) and bool(_HAS_EN_RE.search(s))
    if polish_mode == "smart" and len(s) <= limit and not needs_edit_llm and not has_cn_en:
        return s, False

    sys_prompt = (
        "你是高精度中文语音输入法实时润色器。保持用户原意与自然语气，只修正明显同音错别字、"
        "英文专有名词拼写、口吃重复和标点，若句尾含口语改字/删句指令请直接执行并删除指令本身，"
        "严禁扩写或解释，只输出最终可直接上屏的文本。"
    )
    if audio_profile == "builtin_whisper":
        sys_prompt += " 本次为极轻声耳语收音，请结合语境重点校准轻辅音和英文专有词，绝不编造内容。"
    elif audio_profile == "headset_bt":
        sys_prompt += " 本次为蓝牙耳机收音，请注意校准压缩导致的同音错字。"
    persona_hint = str(_get_persona_summary().get("prompt_hint") or "").strip()
    if persona_hint:
        sys_prompt += f" 背景画像参考：{persona_hint}。"
    mkt_terms = list((_market_vocab_cache or {}).get("llm_context_terms") or [])[:35]
    if mkt_terms:
        sys_prompt += " 近期市场与科技高频新词参考（听音近似优先还原）：" + "、".join(mkt_terms) + "。"

    base_url = (STATE.get("deepseek_base_url") or DEEPSEEK_DEFAULT_BASE).rstrip("/")
    model = (STATE.get("deepseek_model") or DEEPSEEK_DEFAULT_MODEL).strip()
    try:
        r = HTTP.post(
            f"{base_url}/chat/completions",
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            json={
                "model": model,
                "temperature": 0.1,
                "max_tokens": min(2400, max(160, int(len(s) * 2.2) + 80)),
                "messages": [
                    {"role": "system", "content": sys_prompt},
                    {"role": "user", "content": s},
                ],
            },
            timeout=4.5,
        )
        if r.ok:
            choices = r.json().get("choices") or []
            if choices and choices[0].get("finish_reason") != "length":
                out = (((choices[0]).get("message") or {}).get("content") or "").strip()
                if out and len(out) <= max(40, int(len(s) * 2.2)):
                    out = _apply_vertical_dictionary(out, mode=dict_mode)
                    return out, True
    except Exception:
        pass
    return s, False


# ── 火山引擎豆包流式 ASR 原生直连协议（与 Air 端同款，20ms 直连北京节点）──
def _volc_header(msg_type: int, flags: int) -> bytearray:
    return bytearray([0x11, (msg_type << 4) | flags, 0x11, 0x00])


def _volc_init_packet(payload_dict: dict) -> bytes:
    payload = gzip.compress(json.dumps(payload_dict).encode("utf-8"))
    pkt = _volc_header(0b0001, 0b0001)
    pkt.extend((1).to_bytes(4, "big", signed=True))
    pkt.extend(len(payload).to_bytes(4, "big"))
    pkt.extend(payload)
    return bytes(pkt)


def _volc_audio_packet(audio: bytes, is_last: bool = False) -> bytes:
    compressed = gzip.compress(audio, compresslevel=1)
    pkt = _volc_header(0b0010, 0b0010 if is_last else 0b0000)
    pkt.extend(len(compressed).to_bytes(4, "big"))
    pkt.extend(compressed)
    return bytes(pkt)


def _volc_parse_response(data: bytes) -> dict:
    hdr_size = data[0] & 0x0F
    msg_type = data[1] >> 4
    flags = data[1] & 0x0F
    comp = data[2] & 0x0F
    payload = data[hdr_size * 4 :]
    out: dict = {"is_last": bool(flags & 0x02), "message_type": msg_type}
    if flags & 0x01:
        payload = payload[4:]
    if msg_type == 0b1001:
        size = int.from_bytes(payload[:4], "big", signed=True)
        body = payload[4 : 4 + size]
        if comp == 1:
            body = gzip.decompress(body)
        out["payload"] = json.loads(body.decode("utf-8"))
    elif msg_type == 0b1111:
        size = int.from_bytes(payload[4:8], "big")
        body = payload[8 : 8 + size]
        if comp == 1:
            body = gzip.decompress(body)
        out["error_msg"] = body.decode("utf-8", errors="replace")
    return out


def _open_volc_ws(
    app_id: str,
    access_token: str,
    hotwords_json: str = "",
    resource_id: str | None = None,
):
    rid = (resource_id or STATE.get("volc_resource_id") or VOLC_RESOURCE_ID).strip()
    headers = {
        "X-Api-Resource-Id": rid,
        "X-Api-Request-Id": str(uuid.uuid4()),
        "X-Api-App-Key": app_id.strip(),
        "X-Api-Access-Key": access_token.strip(),
    }
    try:
        ws = ws_connect(
            VOLC_STREAM_URL,
            additional_headers=headers,
            open_timeout=4.5,
            close_timeout=1.5,
            proxy=None,
        )
    except Exception:
        headers["X-Api-Request-Id"] = str(uuid.uuid4())
        ws = ws_connect(
            VOLC_FALLBACK_URL,
            additional_headers=headers,
            open_timeout=4.5,
            close_timeout=1.5,
            proxy=None,
        )
    req_cfg: dict = {
        "model_name": "bigmodel",
        "enable_punc": True,
        "enable_itn": True,
        "enable_ddc": True,
        "result_type": "full",
    }
    if hotwords_json:
        req_cfg["corpus"] = {"context": hotwords_json}
    init_payload = {
        "audio": {"format": "pcm", "codec": "raw", "sample_rate": SAMPLE_RATE, "channel": 1},
        "request": req_cfg,
    }
    ws.send(_volc_init_packet(init_payload))
    return ws


def test_volc_credentials(app_id: str, access_token: str) -> tuple[bool, str]:
    """零音频实测火山引擎 APP ID + Access Token，自动兼容 1.0/2.0/小时版/并发版并自动记住可用资源 ID（0 费用）。"""
    aid = (app_id or "").strip()
    tok = (access_token or "").strip()
    if not aid or not tok:
        return False, "请同时填写火山引擎 APP ID 和 Access Token"

    cur = (STATE.get("volc_resource_id") or VOLC_RESOURCE_ID).strip()
    candidates = [cur] + [r for r in VOLC_RESOURCE_CANDIDATES if r != cur]
    last_err = ""
    for rid in candidates:
        ws = None
        try:
            ws = _open_volc_ws(aid, tok, hotwords_json="", resource_id=rid)
            raw = ws.recv(timeout=3.5)
            if isinstance(raw, bytes):
                resp = _volc_parse_response(raw)
                if resp.get("message_type") == 0b1111:
                    last_err = str(resp.get("error_msg") or "鉴权或资源未开通")
                    continue
            if STATE.get("volc_resource_id") != rid:
                STATE["volc_resource_id"] = rid
                with contextlib.suppress(Exception):
                    save_config()
            return True, "火山引擎直连验证成功！"
        except Exception as e:
            last_err = str(e)
            # 若明确是 401 鉴权错误则直接返回，不再浪费时间试其他资源 ID
            if "401" in last_err or "Unauthorized" in last_err:
                return False, "APP ID 或 Access Token 不正确，请核对是否复制完整（不含多余空格）"
        finally:
            if ws is not None:
                with contextlib.suppress(Exception):
                    ws.close()
    return False, f"火山连接失败：{last_err[:80] or '请确认已在火山控制台开通「豆包流式语音识别大模型」'}"


class VolcPrewarmPool:
    """20 秒有效窗的火山直连预热池：日常对话句句 0ms 零握手，闲置自动关闭零空耗。"""

    TTL_SEC = 20.0

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._ws = None
        self._ts = 0.0
        self._timer: threading.Timer | None = None

    def _discard_locked(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None
        ws = self._ws
        self._ws = None
        self._ts = 0.0
        if ws is not None:
            with contextlib.suppress(Exception):
                ws.close()

    def schedule_prewarm(self) -> None:
        if not has_volc_credentials():
            return

        def _worker():
            try:
                ws = _open_volc_ws(
                    STATE["volc_app_id"],
                    STATE["volc_access_token"],
                    hotwords_json=build_hotwords_context_json(),
                )
            except Exception:
                return
            with self._lock:
                self._discard_locked()
                self._ws = ws
                self._ts = time.monotonic()

                def _expire():
                    with self._lock:
                        if self._ws is ws:
                            self._discard_locked()

                t = threading.Timer(self.TTL_SEC, _expire)
                t.daemon = True
                self._timer = t
                t.start()

        threading.Thread(target=_worker, daemon=True).start()

    def claim_or_open(self):
        with self._lock:
            ws = self._ws
            age = time.monotonic() - self._ts if ws is not None else 999.0
            if self._timer is not None:
                self._timer.cancel()
                self._timer = None
            self._ws = None
            self._ts = 0.0
        if ws is not None and age < self.TTL_SEC:
            return ws
        if ws is not None:
            with contextlib.suppress(Exception):
                ws.close()
        return _open_volc_ws(
            STATE["volc_app_id"],
            STATE["volc_access_token"],
            hotwords_json=build_hotwords_context_json(),
        )


_VOLC_POOL = VolcPrewarmPool()


# ── 声学增益器（与 Air 端完全一致：480 耳语门槛 + 3200/12x + 软限幅）──
class WhisperAGC:
    TARGET_RMS = 2200.0
    MAX_GAIN = 10.0
    PEAK_LIMIT = 27500.0
    SOFT_KNEE = 24000.0
    HARD_CEIL = 30000.0
    HPF_ALPHA = 0.963
    WHISPER_RAW_RMS_CEIL = 480.0

    def __init__(self, profile: str = "builtin_mic") -> None:
        cfg = AUDIO_PROFILES.get(profile, AUDIO_PROFILES["builtin_mic"])
        self.profile = profile if profile in AUDIO_PROFILES else "builtin_mic"
        self.target_rms = float(cfg["target_rms"])
        self.max_gain = float(cfg["max_gain"])
        self.min_gate = float(cfg["min_gate"])
        self.gate_mult = float(cfg["gate_mult"])
        self.hangover_frames = int(cfg["hangover_frames"])
        self.noise_floor = 16.0
        self.gain = 1.0
        self.hang = 0
        self.hp_x = 0.0
        self.hp_y = 0.0
        self.pre_x = 0.0
        self._speech_frames = 0
        self._sum_raw_rms = 0.0
        self._recent_rms: list[float] = []

    def is_whisper_utterance(self) -> bool:
        if self._speech_frames < 2:
            return False
        return (self._sum_raw_rms / self._speech_frames) < self.WHISPER_RAW_RMS_CEIL

    def process(self, raw_bytes: bytes) -> tuple[bytes, float]:
        if len(raw_bytes) < 4:
            return raw_bytes, 0.0
        samples = array.array("h")
        samples.frombytes(raw_bytes[: len(raw_bytes) // 2 * 2])
        if not samples:
            return raw_bytes, 0.0
        hp_x, hp_y = self.hp_x, self.hp_y
        alpha = self.HPF_ALPHA
        hp: list[float] = []
        sq = 0.0
        peak = 0.0
        for x in samples:
            y = alpha * (hp_y + x - hp_x)
            hp_x = float(x)
            hp_y = y
            hp.append(y)
            av = -y if y < 0.0 else y
            if av > peak:
                peak = av
            sq += y * y
        self.hp_x, self.hp_y = hp_x, hp_y
        rms = math.sqrt(sq / len(hp))
        self._recent_rms.append(rms)
        if len(self._recent_rms) > 28:
            self._recent_rms.pop(0)
        if len(self._recent_rms) >= 6:
            s_rms = sorted(self._recent_rms)
            low_env = s_rms[max(0, len(s_rms) // 6)]
            if low_env < self.noise_floor:
                self.noise_floor = 0.50 * self.noise_floor + 0.50 * low_env
            elif low_env >= 65.0 and low_env > self.noise_floor * 1.20:
                self.noise_floor = 0.50 * self.noise_floor + 0.50 * low_env
        prev_gain = self.gain
        gate = max(self.min_gate, min(self.noise_floor, 220.0) * self.gate_mult)
        if self.noise_floor >= 50.0:
            # 正常室内有底噪环境：恒定 2.0x (+6dB) 纯线性前级放大（无抽吸、信噪比 100% 保持，避免轻声低于云端 VAD 门槛）
            const_g = 2.0 if (peak <= 0.0 or peak * 2.0 <= self.PEAK_LIMIT) else max(1.0, self.PEAK_LIMIT / peak)
            self.gain = 0.70 * self.gain + 0.30 * const_g
            if rms >= max(gate, self.noise_floor * 1.55):
                self._speech_frames += 1
                self._sum_raw_rms += rms
        elif rms >= gate:
            self.hang = self.hangover_frames
            self._speech_frames += 1
            self._sum_raw_rms += rms
            if rms >= 280.0:
                desired = 1.0
            else:
                safe_max_gain = min(self.max_gain, max(1.0, 280.0 / max(self.noise_floor, 1.0)))
                desired = min(safe_max_gain, max(1.0, self.target_rms / max(rms, 1.0)))
                if peak > 0.0:
                    desired = max(1.0, min(desired, (self.PEAK_LIMIT * 1.45) / peak))
            if desired < self.gain:
                self.gain = 0.35 * self.gain + 0.65 * desired
            else:
                self.gain = 0.20 * self.gain + 0.80 * desired
        elif self.hang > 0:
            self.hang -= 1
            if peak > 0.0 and self.gain * peak > self.PEAK_LIMIT * 1.45:
                self.gain = max(1.0, (self.PEAK_LIMIT * 1.45) / peak)
        else:
            self.noise_floor = self.noise_floor * 0.94 + rms * 0.06
            self.gain = 0.80 * self.gain + 0.20 * 1.0
        if prev_gain <= 1.06 and self.gain <= 1.06:
            return raw_bytes, rms
        g_start = prev_gain
        g_end = self.gain
        dg = (g_end - g_start) / len(hp)
        use_preemph = g_end >= 7.5 and self.profile != "headset_bt"
        pre_x = self.pre_x
        knee = self.SOFT_KNEE
        headroom = self.HARD_CEIL - knee
        out = array.array("h")
        g_cur = g_start
        for y in hp:
            g_cur += dg
            if use_preemph:
                fv = (y - 0.12 * pre_x) * (g_cur / 1.05)
                pre_x = y
            else:
                fv = y * g_cur
                pre_x = y
            if fv > knee:
                d = fv - knee
                fv = knee + headroom * d / (headroom + d)
            elif fv < -knee:
                d = -fv - knee
                fv = -(knee + headroom * d / (headroom + d))
            iv = int(fv)
            if iv > 30000:
                iv = 30000
            elif iv < -30000:
                iv = -30000
            out.append(iv)
        self.pre_x = pre_x
        return out.tobytes(), rms


# ── 麦克风智能路由 + 180ms 预缓冲 + 0.55s 延迟关麦 ─────────────────────
def _list_input_device_names() -> list[str]:
    names: list[str] = []
    try:
        for dev in sd.query_devices():
            if int(dev.get("max_input_channels") or 0) > 0:
                nm = str(dev.get("name") or "").strip()
                if nm and nm not in names:
                    names.append(nm)
    except Exception:
        pass
    STATE["mic_devices"] = names
    return names


def choose_input_device(
    devices=None,
    default_in_idx=None,
    default_out_idx=None,
    mic_policy: str | None = None,
) -> tuple[int | None, str, bool]:
    policy = mic_policy or STATE.get("mic_policy") or "auto"
    if policy not in MIC_POLICY_KEYS and not str(policy).startswith("device:"):
        policy = "auto"
    try:
        if devices is None:
            devices = list(sd.query_devices())
            default_in_idx, default_out_idx = sd.default.device
    except Exception:
        return None, "默认麦克风", False

    in_names: list[str] = []
    for dev in devices:
        if int(dev.get("max_input_channels") or 0) > 0:
            nm = str(dev.get("name") or "").strip()
            if nm and nm not in in_names:
                in_names.append(nm)
    if in_names:
        STATE["mic_devices"] = in_names

    def _name_at(idx) -> str:
        if idx is None or idx < 0 or idx >= len(devices):
            return ""
        return str(devices[idx].get("name") or "")

    in_name = _name_at(default_in_idx) or "默认麦克风"
    out_name = _name_at(default_out_idx)
    in_is_bt = any(k in in_name.lower() for k in _BT_HINTS)
    out_is_bt = any(k in out_name.lower() for k in _BT_HINTS)

    if str(policy).startswith("device:"):
        wanted = str(policy)[len("device:") :].strip()
        for idx, dev in enumerate(devices):
            if int(dev.get("max_input_channels") or 0) > 0 and str(dev.get("name") or "").strip() == wanted:
                return idx, wanted, False
    if policy == "system":
        return default_in_idx, in_name, False
    if policy == "builtin" or (policy == "auto" and in_is_bt):
        for idx, dev in enumerate(devices):
            if int(dev.get("max_input_channels") or 0) > 0:
                nm = str(dev.get("name") or "")
                if any(k in nm.lower() for k in _BUILTIN_HINTS):
                    return idx, nm, bool(in_is_bt or out_is_bt)
    if policy == "auto" and out_is_bt and any(k in in_name.lower() for k in _BUILTIN_HINTS):
        return default_in_idx, in_name, True
    return default_in_idx, in_name, False


class StandaloneMicManager:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._stream = None
        self._active_cb = None
        self._close_timer: threading.Timer | None = None
        self._preroll: list[bytes] = []

    def _on_audio(self, indata, frames, t_info, status):
        raw = bytes(indata)
        cb = self._active_cb
        if cb is not None:
            cb(raw)
        else:
            self._preroll.append(raw)
            if len(self._preroll) > 6:
                self._preroll.pop(0)

    def acquire(self, callback) -> list[bytes]:
        with self._lock:
            if self._close_timer is not None:
                self._close_timer.cancel()
                self._close_timer = None
            pre = list(self._preroll)
            self._preroll.clear()
            self._active_cb = callback
            if self._stream is not None and getattr(self._stream, "active", False):
                return pre
            dev_idx, mic_name, routed_bt = choose_input_device()
            STATE["mic_name"] = mic_name
            STATE["routed_builtin_for_hifi"] = routed_bt
            kwargs = {
                "samplerate": SAMPLE_RATE,
                "channels": 1,
                "dtype": "int16",
                "blocksize": BLOCK_SAMPLES,
                "callback": self._on_audio,
            }
            if dev_idx is not None:
                kwargs["device"] = dev_idx
            self._stream = sd.RawInputStream(**kwargs)
            self._stream.start()
            return pre

    def release(self, idle_close_sec: float = 0.55) -> None:
        def _close_if_idle():
            with self._lock:
                if self._active_cb is not None:
                    return
                if self._stream is not None:
                    with contextlib.suppress(Exception):
                        self._stream.stop()
                        self._stream.close()
                    self._stream = None
                self._preroll.clear()

        with self._lock:
            self._active_cb = None
            if self._close_timer is not None:
                self._close_timer.cancel()
            t = threading.Timer(idle_close_sec, _close_if_idle)
            t.daemon = True
            self._close_timer = t
            t.start()


_MIC_MGR = StandaloneMicManager()


# ── CoreGraphics 极速轮询、右 Command 拦截与免剪贴板直敲上屏 ──────────
try:
    _cg = ctypes.CDLL("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
    _cf = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
    _cg.CGEventSourceFlagsState.argtypes = [ctypes.c_int32]
    _cg.CGEventSourceFlagsState.restype = ctypes.c_uint64
    _cg.CGEventSourceSecondsSinceLastEventType.argtypes = [ctypes.c_int32, ctypes.c_uint32]
    _cg.CGEventSourceSecondsSinceLastEventType.restype = ctypes.c_double
    _cg.CGPreflightPostEventAccess.argtypes = []
    _cg.CGPreflightPostEventAccess.restype = ctypes.c_bool
    _cg.CGRequestPostEventAccess.argtypes = []
    _cg.CGRequestPostEventAccess.restype = ctypes.c_bool
    _cg.CGEventSourceCreate.argtypes = [ctypes.c_int32]
    _cg.CGEventSourceCreate.restype = ctypes.c_void_p
    _cg.CGEventCreateKeyboardEvent.argtypes = [ctypes.c_void_p, ctypes.c_uint16, ctypes.c_bool]
    _cg.CGEventCreateKeyboardEvent.restype = ctypes.c_void_p
    _cg.CGEventSetFlags.argtypes = [ctypes.c_void_p, ctypes.c_uint64]
    _cg.CGEventSetFlags.restype = None
    _cg.CGEventKeyboardSetUnicodeString.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p]
    _cg.CGEventKeyboardSetUnicodeString.restype = None
    _cg.CGEventPost.argtypes = [ctypes.c_uint32, ctypes.c_void_p]
    _cg.CGEventPost.restype = None
    _cf.CFRelease.argtypes = [ctypes.c_void_p]
except Exception:
    _cg = None
    _cf = None

try:
    _as = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices")
    _as.AXIsProcessTrusted.argtypes = []
    _as.AXIsProcessTrusted.restype = ctypes.c_bool
    _as.AXIsProcessTrustedWithOptions.argtypes = [ctypes.c_void_p]
    _as.AXIsProcessTrustedWithOptions.restype = ctypes.c_bool
except Exception:
    _as = None


def check_acc() -> bool:
    if _as is not None:
        with contextlib.suppress(Exception):
            if bool(_as.AXIsProcessTrusted()):
                return True
    if _cg is None:
        return False
    try:
        return bool(_cg.CGPreflightPostEventAccess())
    except Exception:
        return False


def _trigger_ax_prompt_dialog() -> None:
    """调用 macOS 官方 AXIsProcessTrustedWithOptions(Prompt=True)，让系统自动把 AVI.app 注册进辅助功能列表。"""
    try:
        # 优先通过 PyObjC ApplicationServices 原生桥接触发系统授权弹窗并登记 AVI.app
        import ApplicationServices as _AppSvc

        _AppSvc.AXIsProcessTrustedWithOptions({_AppSvc.kAXTrustedCheckOptionPrompt: True})
        return
    except Exception:
        pass
    if _as is not None and _cf is not None:
        with contextlib.suppress(Exception):
            # ctypes 兜底构造真正的 CFDictionaryRef {kAXTrustedCheckOptionPrompt: kCFBooleanTrue}
            k_prompt = ctypes.c_void_p.in_dll(_as, "kAXTrustedCheckOptionPrompt")
            k_true = ctypes.c_void_p.in_dll(_cf, "kCFBooleanTrue")
            _cf.CFDictionaryCreate.argtypes = [
                ctypes.c_void_p,
                ctypes.POINTER(ctypes.c_void_p),
                ctypes.POINTER(ctypes.c_void_p),
                ctypes.c_long,
                ctypes.c_void_p,
                ctypes.c_void_p,
            ]
            _cf.CFDictionaryCreate.restype = ctypes.c_void_p
            keys = (ctypes.c_void_p * 1)(k_prompt.value)
            vals = (ctypes.c_void_p * 1)(k_true.value)
            d_ref = _cf.CFDictionaryCreate(None, keys, vals, 1, None, None)
            if d_ref:
                try:
                    _as.AXIsProcessTrustedWithOptions(d_ref)
                finally:
                    _cf.CFRelease(d_ref)


def _locate_avi_app_path() -> str:
    for p in (
        "/Applications/Brisa.app",
        os.path.expanduser("~/Applications/Brisa.app"),
        "/Applications/AVI.app",
        os.path.expanduser("~/Applications/AVI.app"),
    ):
        if os.path.isdir(p):
            return p
    return "/Applications/Brisa.app"


def request_acc() -> None:
    _trigger_ax_prompt_dialog()
    if _cg is not None:
        with contextlib.suppress(Exception):
            _cg.CGRequestPostEventAccess()
    with contextlib.suppress(Exception):
        subprocess.Popen(
            ["/usr/bin/open", "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )


_onboarding_srv = None


def _ensure_ui_server():
    global _onboarding_srv
    from avi import onboarding_ui

    def _on_save(payload: dict) -> dict:
        if payload.get("_learned_action"):
            lstore, _ = _get_standalone_learner()
            if lstore is not None:
                act = str(payload.get("action") or "")
                if act == "approve":
                    lstore.approve_candidate(str(payload.get("key") or ""))
                elif act == "dismiss":
                    lstore.dismiss_candidate(str(payload.get("key") or ""))
                elif act == "remove":
                    lstore.remove_learned(str(payload.get("wrong") or ""))
                elif act == "add":
                    lstore.add_manual_rule(
                        str(payload.get("wrong") or ""), str(payload.get("right") or "")
                    )
                return lstore.get_snapshot()
            return {"learned": [], "candidates": []}
        if isinstance(payload.get("topics"), list):
            STATE["topics"] = [str(x).strip() for x in payload["topics"] if str(x).strip()]
        if isinstance(payload.get("selected_topics"), list):
            STATE["topics"] = [str(x).strip() for x in payload["selected_topics"] if str(x).strip()]
        if "custom_words" in payload:
            STATE["custom_words"] = onboarding_ui.sanitize_custom_words(payload.get("custom_words"))
        if payload.get("volc_app_id"):
            STATE["volc_app_id"] = str(payload["volc_app_id"]).strip()
        if payload.get("volc_access_token"):
            STATE["volc_access_token"] = str(payload["volc_access_token"]).strip()
        if "deepseek_api_key" in payload:
            STATE["deepseek_api_key"] = str(payload.get("deepseek_api_key") or "").strip()
        hk = payload.get("hold_key") or payload.get("ptt_key")
        if hk in PTT_KEY_LABELS:
            STATE["ptt_key"] = str(hk)
            if STATE.get("toggle_key") == STATE["ptt_key"]:
                STATE["toggle_key"] = "off"
        if "toggle_key" in payload and (payload["toggle_key"] in PTT_KEY_LABELS or payload["toggle_key"] == "off"):
            tk = str(payload["toggle_key"])
            STATE["toggle_key"] = "off" if (tk != "off" and tk == STATE["ptt_key"]) else tk
        if payload.get("trigger_mode") in TRIGGER_MODE_LABELS:
            STATE["trigger_mode"] = str(payload["trigger_mode"])
        if payload.get("polish_mode") in {c for c, _ in POLISH_MODES}:
            STATE["polish"] = str(payload["polish_mode"])
        if payload.get("punctuation_mode") in ("all", "no_trailing", "none"):
            STATE["punctuation_mode"] = str(payload["punctuation_mode"])
        if payload.get("spacing_mode") in ("auto", "none", "keep"):
            STATE["spacing_mode"] = str(payload["spacing_mode"])
        if "undo_restore_raw" in payload:
            STATE["undo_restore_raw"] = bool(payload.get("undo_restore_raw"))
        if "auto_learn_edits" in payload:
            STATE["auto_learn_edits"] = bool(payload.get("auto_learn_edits"))
        mp = str(payload.get("mic_policy") or "")
        if mp and (mp in MIC_POLICY_KEYS or mp.startswith("device:")):
            STATE["mic_policy"] = mp
            _MIC_MGR.release(idle_close_sec=0.05)
        if payload.get("onboarding_done"):
            STATE["onboarding_done"] = True
        summary = onboarding_ui.build_persona_summary(STATE["topics"], STATE["custom_words"])
        if STATE.get("domain") == "auto" and summary.get("recommended_domain"):
            STATE["domain"] = summary["recommended_domain"]
        save_config()
        if has_volc_credentials():
            _VOLC_POOL.schedule_prewarm()
        _trigger_ui_refresh()
        if payload.get("onboarding_done"):
            _overlay_flash(
                f"[ok] 画像「{summary['persona_title']}」已生效 · 解锁 {summary['unlocked_count']} 专属词",
                sec=2.8,
            )
        summary["prefs"] = {
            "hold_key": STATE["ptt_key"],
            "toggle_key": STATE.get("toggle_key") or "off",
            "polish_mode": STATE["polish"],
            "punctuation_mode": STATE.get("punctuation_mode") or "all",
            "spacing_mode": STATE.get("spacing_mode") or "keep",
            "undo_restore_raw": bool(STATE.get("undo_restore_raw", True)),
            "mic_policy": STATE["mic_policy"],
        }
        return summary

    def _get_ui_state() -> dict:
        _list_input_device_names()
        st = dict(STATE)
        st["hold_key"] = STATE["ptt_key"]
        st["polish_mode"] = STATE["polish"]
        st["active_mic_name"] = STATE.get("mic_name") or "系统默认麦克风"
        st["selected_topics"] = list(STATE.get("topics") or [])
        lstore, _ = _get_standalone_learner()
        if lstore is not None:
            snap = lstore.get_snapshot()
            st["learned_items"] = snap.get("learned") or []
            st["learned_candidates"] = snap.get("candidates") or []
        return st

    if _onboarding_srv is None:
        _onboarding_srv = onboarding_ui.StandaloneOnboardingServer(
            get_state=_get_ui_state,
            on_save=_on_save,
            on_test_keys=test_volc_credentials,
            on_grant_acc=request_acc,
            on_reveal_app=lambda: subprocess.Popen(
                ["/usr/bin/open", "-R", _locate_avi_app_path()],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            ),
            check_acc=check_acc,
            app_version=APP_VERSION,
        )
    return _onboarding_srv


def open_onboarding_wizard() -> str | None:
    """在屏幕中央以 macOS 原生桌面弹窗打开 Brisa 首次引导与 API Key 配置。"""
    try:
        srv = _ensure_ui_server()
        url = srv.start()
        from avi import native_window

        native_window.open_native_window(
            url,
            key="onboarding",
            title="Brisa 微风 · 首次配置",
            width=820,
            height=620,
            min_width=700,
            min_height=500,
            fallback_browser=True,
        )
        return url
    except Exception:
        return None


def open_settings_window() -> str | None:
    """在屏幕中央以 macOS 原生桌面弹窗打开「Brisa 偏好设置」（不跳转浏览器）。"""
    try:
        srv = _ensure_ui_server()
        url = srv.start_settings()
        from avi import native_window

        native_window.open_native_window(
            url,
            key="settings",
            title="Brisa 微风 · 偏好设置",
            width=760,
            height=560,
            min_width=660,
            min_height=460,
            fallback_browser=True,
        )
        return url
    except Exception:
        return None


def _version_tuple(v: str) -> tuple[int, ...]:
    nums = [int(x) for x in re.findall(r"\d+", str(v or ""))]
    return tuple(nums) if nums else (0,)


def _fetch_latest_manifest(custom_url: str = "") -> tuple[dict | None, str]:
    """多线路拉取版本清单（优先国内高速镜像 jsDelivr，自动兜底 GitHub Pages）。"""
    urls: list[str] = []
    if custom_url:
        urls.append(custom_url.strip())
    for u in DEFAULT_UPDATE_MANIFEST_URLS:
        if u and u not in urls:
            urls.append(u)
    last_err = "未配置云端更新地址"
    for u in urls:
        try:
            r = HTTP.get(u, headers={"Cache-Control": "no-store"}, timeout=7)
            if r.ok:
                meta = r.json()
                if isinstance(meta, dict) and meta.get("version"):
                    return meta, u
            last_err = f"HTTP {r.status_code}"
        except Exception as e:
            last_err = str(e)
    return None, last_err


def check_and_apply_manifest_update(manifest_url: str = "") -> tuple[bool, str]:
    """Brisa 安全多文件云端更新：校验版本号 + SHA-256 + Python 语法 + 旧版备份，绝不触碰用户 API Key。"""
    meta, src_or_err = _fetch_latest_manifest(manifest_url)
    if meta is None:
        return False, f"检查更新失败（{src_or_err}）"
    try:
        latest = str(meta.get("version") or "").strip()
        notes = str(meta.get("notes") or "").strip()
        if not latest or _version_tuple(latest) <= _version_tuple(APP_VERSION):
            return False, f"当前已是最新版本 v{APP_VERSION}"

        # 支持多文件同步更新（客户端脚本 + 圆泡泡欢迎页 + 行业词库）或单文件 script_url
        files_spec = meta.get("files") or []
        if not files_spec and meta.get("script_url"):
            files_spec = [
                {
                    "rel": "avi_standalone_mac.py",
                    "urls": [str(meta["script_url"])],
                    "sha256": str(meta.get("sha256") or ""),
                }
            ]
        if not files_spec:
            return False, f"发现新版本 v{latest}（{notes or '请访问官网下载覆盖安装，Key 100% 保留'}）"

        staged: list[tuple[str, bytes]] = []
        for spec in files_spec:
            rel = str(spec.get("rel") or "").strip().lstrip("/")
            if not rel or ".." in rel:
                return False, "更新清单路径非法，已中止"
            cand_urls = list(spec.get("urls") or [])
            if spec.get("url"):
                cand_urls.insert(0, str(spec["url"]))
            exp_sha = str(spec.get("sha256") or "").strip().lower()
            raw_bytes = None
            for u in cand_urls:
                try:
                    rs = HTTP.get(u, headers={"Cache-Control": "no-store"}, timeout=15)
                    if rs.ok and rs.content:
                        raw_bytes = rs.content
                        break
                except Exception:
                    continue
            if raw_bytes is None:
                return False, f"下载 v{latest} ({rel}) 失败，请稍后重试"
            if exp_sha and hashlib.sha256(raw_bytes).hexdigest().lower() != exp_sha:
                return False, f"文件 {rel} 校验值不匹配，已中止更新"
            if rel.endswith(".py"):
                compile(raw_bytes.decode("utf-8"), f"<brisa_update:{rel}>", "exec")
            staged.append((rel, raw_bytes))

        # 全部校验通过后才依次备份并原子替换
        for rel, raw_bytes in staged:
            target = os.path.join(APP_DIR, rel)
            os.makedirs(os.path.dirname(target), exist_ok=True)
            if os.path.exists(target):
                shutil.copy2(target, target + ".bak")
            tmp_path = target + ".new"
            with open(tmp_path, "wb") as f:
                f.write(raw_bytes)
            os.replace(tmp_path, target)

        return True, f"已升级至 Brisa v{latest}（{notes or '已保留全部 API Key'}），正在重启…"
    except Exception as e:
        return False, f"检查更新异常：{e}"


def _post_key(src, keycode: int, flags: int = 0) -> None:
    if _cg is None or _cf is None:
        return
    down = _cg.CGEventCreateKeyboardEvent(src, keycode, True)
    up = _cg.CGEventCreateKeyboardEvent(src, keycode, False)
    if down:
        _cg.CGEventSetFlags(down, flags)
        _cg.CGEventPost(0, down)
        _cf.CFRelease(down)
    if up:
        _cg.CGEventSetFlags(up, flags)
        _cg.CGEventPost(0, up)
        _cf.CFRelease(up)


def type_text_direct(text: str, press_enter: bool = False) -> bool:
    if not text and not press_enter:
        return False
    if not check_acc() or _cg is None or _cf is None:
        if text:
            with contextlib.suppress(Exception):
                subprocess.run(["pbcopy"], input=text.encode("utf-8"), timeout=2)
        return False
    src = _cg.CGEventSourceCreate(1)
    if not src:
        return False
    try:
        lines = text.replace("\r\n", "\n").split("\n")
        for idx, line in enumerate(lines):
            if idx > 0:
                _post_key(src, 36, 0x20000)
                time.sleep(0.01)
            for i in range(0, len(line), 16):
                chunk = line[i : i + 16]
                u16 = chunk.encode("utf-16-le")
                units = len(u16) // 2
                buf = (ctypes.c_uint16 * units).from_buffer_copy(u16)
                ev_d = _cg.CGEventCreateKeyboardEvent(src, 0, True)
                ev_u = _cg.CGEventCreateKeyboardEvent(src, 0, False)
                if ev_d:
                    _cg.CGEventSetFlags(ev_d, 0)
                    _cg.CGEventKeyboardSetUnicodeString(ev_d, units, buf)
                    _cg.CGEventPost(0, ev_d)
                    _cf.CFRelease(ev_d)
                if ev_u:
                    _cg.CGEventSetFlags(ev_u, 0)
                    _cg.CGEventKeyboardSetUnicodeString(ev_u, units, buf)
                    _cg.CGEventPost(0, ev_u)
                    _cf.CFRelease(ev_u)
                time.sleep(0.003)
        if press_enter:
            time.sleep(0.03)
            _post_key(src, 36, 0)
        return True
    finally:
        _cf.CFRelease(src)


def ptt_key_short_label(code: str | None = None) -> str:
    k = (code or STATE.get("ptt_key") or "opt_r").strip()
    return PTT_KEY_LABELS.get(k, "右 Option ⌥")


def trigger_mode_short_label(code: str | None = None) -> str:
    m = (code or STATE.get("trigger_mode") or "hold").strip()
    return TRIGGER_MODE_LABELS.get(m, "按住说话")


def is_ptt_key_pressed(flags: int, ptt_key: str) -> bool:
    if ptt_key == "cmd_r":
        return bool(flags & 0x10) and not bool(flags & 0x08) and not bool(flags & 0x000E0000)
    if ptt_key == "ctrl_r":
        return bool(flags & 0x2000) and not bool(flags & 0x0001) and not bool(flags & 0x001A0000)
    if ptt_key == "fn":
        return bool(flags & 0x800000) and not bool(flags & 0x001E0000)
    return bool(flags & 0x40) and not bool(flags & 0x20) and not bool(flags & 0x00160000)


_undo_raw_lock = threading.Lock()
_undo_raw_pending: tuple[str, float] | None = None
_tap_anykey_stop_seq = 0
_tap_esc_seq = 0


def _record_standalone_undo_raw(raw_text: str, final_text: str) -> None:
    global _undo_raw_pending
    raw_s = (raw_text or "").strip()
    fin_s = (final_text or "").strip()
    STATE["last_raw_text"] = raw_s
    STATE["last_final_text"] = fin_s
    with _undo_raw_lock:
        if bool(STATE.get("undo_restore_raw", True)) and raw_s and fin_s and raw_s != fin_s:
            _undo_raw_pending = (raw_s, time.monotonic())
        else:
            _undo_raw_pending = None


def _consume_standalone_undo_raw(ttl_sec: float = 15.0) -> str | None:
    global _undo_raw_pending
    with _undo_raw_lock:
        if _undo_raw_pending is None:
            return None
        raw_s, ts = _undo_raw_pending
        _undo_raw_pending = None
    if (time.monotonic() - ts) > ttl_sec:
        return None
    return raw_s


def _clear_standalone_undo_raw() -> None:
    global _undo_raw_pending
    with _undo_raw_lock:
        _undo_raw_pending = None


def _start_rcmd_tap_suppressor() -> None:
    def _worker():
        global _tap_anykey_stop_seq, _tap_esc_seq
        try:
            import Quartz
        except Exception:
            return
        tap_holder = [None]
        other_pressed = [False]
        rcmd_down = [False]
        cmd_mask = int(Quartz.kCGEventFlagMaskCommand)
        other_mod_mask = int(
            Quartz.kCGEventFlagMaskShift
            | Quartz.kCGEventFlagMaskAlternate
            | Quartz.kCGEventFlagMaskControl
        )

        def _cb(proxy, etype, event, refcon):
            global _tap_anykey_stop_seq, _tap_esc_seq
            try:
                if etype in (Quartz.kCGEventTapDisabledByTimeout, Quartz.kCGEventTapDisabledByUserInput):
                    if tap_holder[0] is not None:
                        Quartz.CGEventTapEnable(tap_holder[0], True)
                    return event
                uses_rcmd = (STATE.get("ptt_key") == "cmd_r") or (STATE.get("toggle_key") == "cmd_r")
                if etype == Quartz.kCGEventFlagsChanged and uses_rcmd:
                    kc = Quartz.CGEventGetIntegerValueField(event, Quartz.kCGKeyboardEventKeycode)
                    flags = Quartz.CGEventGetFlags(event)
                    if kc == 54:
                        is_down = bool(flags & 0x10)
                        if is_down:
                            rcmd_down[0] = True
                            other_pressed[0] = False
                            return None
                        if rcmd_down[0]:
                            rcmd_down[0] = False
                            if not other_pressed[0]:
                                return None
                elif etype == Quartz.kCGEventKeyDown:
                    kc = int(Quartz.CGEventGetIntegerValueField(event, Quartz.kCGKeyboardEventKeycode))
                    flags = int(Quartz.CGEventGetFlags(event))
                    if rcmd_down[0]:
                        other_pressed[0] = True
                    # 免按持续输入期间：按 Esc 取消，按任意其他键正常结束并屏蔽该键防误输入
                    if STATE.get("locked") and STATE.get("recording") and not rcmd_down[0]:
                        if kc == 53:
                            _tap_esc_seq += 1
                        else:
                            _tap_anykey_stop_seq += 1
                        return None
                    # 非录音态：检测纯 ⌘+Z 恢复润色前原文（不吞事件，先让前台 App 原生撤销）
                    is_cmd_z = (kc == 6) and bool(flags & cmd_mask) and not bool(flags & other_mod_mask)
                    if is_cmd_z:
                        raw_txt = _consume_standalone_undo_raw()
                        if raw_txt:
                            def _restore(txt: str) -> None:
                                time.sleep(0.09)
                                if type_text_direct(txt):
                                    _overlay_flash("[ok] 已恢复识别原文（再按 ⌘+Z 可撤回）", sec=1.6)
                            threading.Thread(target=_restore, args=(raw_txt,), daemon=True).start()
                    else:
                        _clear_standalone_undo_raw()
            except Exception:
                pass
            return event

        try:
            mask = (1 << Quartz.kCGEventFlagsChanged) | (1 << Quartz.kCGEventKeyDown)
            tap = Quartz.CGEventTapCreate(
                Quartz.kCGSessionEventTap,
                Quartz.kCGHeadInsertEventTap,
                Quartz.kCGEventTapOptionDefault,
                mask,
                _cb,
                None,
            )
            if not tap:
                return
            tap_holder[0] = tap
            src = Quartz.CFMachPortCreateRunLoopSource(None, tap, 0)
            rl = Quartz.CFRunLoopGetCurrent()
            Quartz.CFRunLoopAddSource(rl, src, Quartz.kCFRunLoopCommonModes)
            Quartz.CGEventTapEnable(tap, True)
            Quartz.CFRunLoopRun()
        except Exception:
            pass

    threading.Thread(target=_worker, daemon=True).start()


def _find_avi_app_path() -> str:
    return _locate_avi_app_path()


def is_login_autostart_enabled() -> bool:
    return os.path.isfile(LAUNCH_AGENT_PATH)


def set_login_autostart(enabled: bool) -> bool:
    try:
        uid = str(os.getuid())
        if not enabled:
            with contextlib.suppress(Exception):
                subprocess.run(
                    ["launchctl", "bootout", f"gui/{uid}/{LAUNCH_AGENT_LABEL}"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=4,
                )
            if os.path.exists(LAUNCH_AGENT_PATH):
                os.remove(LAUNCH_AGENT_PATH)
            return True
        app_path = _find_avi_app_path()
        os.makedirs(os.path.dirname(LAUNCH_AGENT_PATH), exist_ok=True)
        plist_xml = (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" '
            '"http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n'
            '<plist version="1.0">\n<dict>\n'
            f'  <key>Label</key><string>{LAUNCH_AGENT_LABEL}</string>\n'
            '  <key>ProgramArguments</key>\n  <array>\n'
            '    <string>/usr/bin/open</string>\n'
            f'    <string>{app_path}</string>\n  </array>\n'
            '  <key>RunAtLoad</key><true/>\n</dict>\n</plist>\n'
        )
        tmp = LAUNCH_AGENT_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(plist_xml)
        os.replace(tmp, LAUNCH_AGENT_PATH)
        return True
    except Exception:
        return False


# ── 全程统一青瓷微风悬浮条（零 Emoji · 零突跳 · 防卡屏看门狗）─────────
_BAR_LEVELS = {"▁": 0.12, "▂": 0.28, "▃": 0.44, "▄": 0.60, "▅": 0.76, "▆": 0.90, "▇": 1.0}
_LEAD_EMOJI_RE = re.compile(r"^(?:\[(?:listen|polish|ok|sent|cancel|warn|info)\]|🎙️?|🎧|✨|✅|🚀|🚫|⚠️?|📋|🔴|⚡|⏳|📡|🗑️?|🫧|🔄|ℹ️?)\s*")
_LEAD_BARS_RE = re.compile(r"^[▁▂▃▄▅▆▇]+\s*")


def parse_overlay_state(raw_text: str) -> tuple[str, float, str]:
    s = (raw_text or "").strip()
    kind, level = "listening", 0.25
    if s.startswith(("[polish]", "✨")):
        kind, level = "polishing", 0.55
    elif s.startswith(("[sent]", "🚀")):
        kind, level = "sent", 1.0
    elif s.startswith(("[ok]", "✅")):
        kind, level = "success", 1.0
    elif s.startswith(("[cancel]", "🚫")):
        kind, level = "cancelled", 0.0
    elif s.startswith(("[warn]", "⚠️", "⚠", "📋", "⚡")):
        kind, level = "warning", 0.0
    elif s.startswith(("[info]", "ℹ️", "ℹ", "🔄")):
        kind, level = "polishing", 0.48
    for _ in range(3):
        m_e = _LEAD_EMOJI_RE.match(s)
        if m_e:
            s = s[m_e.end() :].lstrip()
            continue
        m_b = _LEAD_BARS_RE.match(s)
        if m_b:
            vals = [_BAR_LEVELS.get(ch, 0.2) for ch in m_b.group(0).strip()]
            if vals:
                level = max(vals)
            s = s[m_b.end() :].lstrip()
            continue
        break
    if kind == "listening" and (
        s.startswith("正在听") or s.startswith("正在聆听") or s.startswith("锁定录音中") or s.startswith("持续输入中")
    ):
        kind = "listening_idle"
        s = s.replace("（", " · ").replace("）", "")
    return kind, level, s


def _draw_brisa_breeze_mark(
    AK,
    ox: float,
    oy: float,
    scale: float,
    main_col,
    soft_col,
    phase: float = 0.0,
    boost: float = 0.0,
    bold_scale: float = 1.0,
) -> None:
    """绘制整齐同频波浪微风：三道舒展横向 S 波浪气流，极紧同频齐步流动，既有波浪感又有质感。"""
    streams = (
        (0.20, 0.82, 0.74, 0.027, False, 0.00),
        (0.08, 0.92, 0.50, 0.034, True,  0.14),
        (0.18, 0.76, 0.26, 0.025, False, 0.28),
    )
    steps = 28
    left_tip, right_tip, peak_pos = 0.16, 0.24, 0.58
    for x0, x1, y_base, max_r, is_main, ph_off in streams:
        col = main_col if is_main else soft_col
        gust = math.sin(phase - ph_off) * boost
        dx = gust * 0.036
        ax0 = max(0.03, x0 + dx)
        ax1 = min(0.97, x1 + dx)
        static_amp = 0.062
        live_amp = 0.098 * boost
        pts = []
        for k in range(steps + 1):
            u = k / steps
            s_env = math.sin(u * math.pi)
            env = 0.28 + 0.72 * s_env
            x = ax0 + (ax1 - ax0) * u
            static_wave = math.sin(u * 2.0 * math.pi) * static_amp * env
            live_wave = math.sin(u * 2.0 * math.pi - phase * 1.18 + ph_off) * live_amp * (0.24 + 0.76 * s_env)
            wave = static_wave * (1.0 - 0.65 * boost) + live_wave
            pts.append((ox + x * scale, oy + (y_base + wave) * scale))

        left_e, right_e = [], []
        for idx, (x, y) in enumerate(pts):
            u = idx / steps
            if u <= peak_pos:
                t = u / peak_pos
                prof = left_tip + (1.0 - left_tip) * (math.sin(t * math.pi * 0.5) ** 0.85)
            else:
                t = (u - peak_pos) / max(1e-6, 1.0 - peak_pos)
                prof = right_tip + (1.0 - right_tip) * (math.cos(t * math.pi * 0.5) ** 0.75)
            r = max_r * bold_scale * scale * prof
            if idx == 0:
                tx, ty = pts[1][0] - x, pts[1][1] - y
            elif idx == steps:
                tx, ty = x - pts[-2][0], y - pts[-2][1]
            else:
                tx, ty = pts[idx + 1][0] - pts[idx - 1][0], pts[idx + 1][1] - pts[idx - 1][1]
            ln = math.hypot(tx, ty) or 1.0
            nx, ny = -ty / ln, tx / ln
            left_e.append((x + nx * r, y + ny * r))
            right_e.append((x - nx * r, y - ny * r))

        bp = AK.NSBezierPath.bezierPath()
        bp.moveToPoint_(left_e[0])
        for pt in left_e[1:]:
            bp.lineToPoint_(pt)
        bp.lineToPoint_(pts[-1])
        for pt in reversed(right_e):
            bp.lineToPoint_(pt)
        bp.closePath()
        col.setFill()
        bp.fill()
        for end_pt, tip_ratio in ((pts[0], left_tip), (pts[-1], right_tip)):
            er = max_r * bold_scale * scale * tip_ratio
            AK.NSBezierPath.bezierPathWithOvalInRect_(
                AK.NSMakeRect(end_pt[0] - er, end_pt[1] - er, er * 2.0, er * 2.0)
            ).fill()


_BADGE_CLS = None


def _get_pulse_badge_cls(AK):
    global _BADGE_CLS
    if _BADGE_CLS is not None:
        return _BADGE_CLS

    class _StandalonePulseBadge(AK.NSView):
        def setKind_level_(self, kind: str, level: float) -> None:
            self._kind = kind
            lvl = max(0.05, min(1.0, float(level)))
            self._target_level = lvl
            if not hasattr(self, "_smooth_level"):
                self._smooth_level = max(0.42, lvl)
            self.setNeedsDisplay_(True)

        def tickAnim(self) -> None:
            kind = getattr(self, "_kind", "listening_idle")
            target = float(getattr(self, "_target_level", 0.42))
            cur = float(getattr(self, "_smooth_level", 0.42))
            if kind in ("listening", "listening_idle"):
                goal = max(0.40, target)
                self._smooth_level = cur + (goal - cur) * 0.28
                self._phase = float(getattr(self, "_phase", 0.0)) + 0.34
                self.setNeedsDisplay_(True)
            elif kind == "polishing":
                self._smooth_level = cur + (0.56 - cur) * 0.22
                self._phase = float(getattr(self, "_phase", 0.0)) + 0.26
                self.setNeedsDisplay_(True)
            elif abs(cur - 0.48) > 0.015:
                self._smooth_level = cur + (0.48 - cur) * 0.30
                self.setNeedsDisplay_(True)

        def drawRect_(self, dirty_rect):
            try:
                kind = getattr(self, "_kind", "listening_idle")
                smooth = float(getattr(self, "_smooth_level", 0.44))
                phase = float(getattr(self, "_phase", 0.0))
                w, h = self.bounds().size.width, self.bounds().size.height
                cx, cy = w / 2.0, h / 2.0
                celadon = AK.NSColor.colorWithCalibratedRed_green_blue_alpha_(0.13, 0.48, 0.37, 1.0)
                sage = AK.NSColor.colorWithCalibratedRed_green_blue_alpha_(0.27, 0.64, 0.52, 1.0)
                mint = AK.NSColor.colorWithCalibratedRed_green_blue_alpha_(0.10, 0.52, 0.36, 1.0)
                coral = AK.NSColor.colorWithCalibratedRed_green_blue_alpha_(0.76, 0.25, 0.28, 1.0)
                muted = AK.NSColor.colorWithCalibratedRed_green_blue_alpha_(0.46, 0.49, 0.47, 0.90)

                is_live = kind in ("listening", "listening_idle")
                is_polish = kind == "polishing"
                boost = max(0.40, min(1.0, smooth ** 0.68))

                ring = AK.NSBezierPath.bezierPathWithOvalInRect_(AK.NSMakeRect(1.5, 1.5, w - 3.0, h - 3.0))
                if is_live or is_polish:
                    ring_rgb, fill_a, stroke_a, center_col = (0.13, 0.48, 0.37), 0.10 + 0.07 * boost, 0.32 + 0.28 * boost, celadon
                elif kind in ("success", "sent"):
                    ring_rgb, fill_a, stroke_a, center_col = (0.12, 0.48, 0.35), 0.12, 0.48, mint
                elif kind == "warning":
                    ring_rgb, fill_a, stroke_a, center_col = (0.76, 0.25, 0.28), 0.12, 0.48, coral
                else:
                    ring_rgb, fill_a, stroke_a, center_col = (0.46, 0.49, 0.47), 0.08, 0.28, muted

                AK.NSColor.colorWithCalibratedRed_green_blue_alpha_(ring_rgb[0], ring_rgb[1], ring_rgb[2], fill_a).setFill()
                ring.fill()
                ring.setLineWidth_(1.3)
                AK.NSColor.colorWithCalibratedRed_green_blue_alpha_(ring_rgb[0], ring_rgb[1], ring_rgb[2], stroke_a).setStroke()
                ring.stroke()

                mark_boost = boost if is_live else (0.38 if is_polish else 0.0)
                main_c = celadon if (is_live or is_polish) else center_col
                pad = w * 0.12
                _draw_brisa_breeze_mark(
                    AK,
                    pad,
                    pad,
                    w - 2.0 * pad,
                    main_c,
                    sage,
                    phase=phase,
                    boost=mark_boost,
                    bold_scale=1.12,
                )
            except Exception:
                pass

    _BADGE_CLS = _StandalonePulseBadge
    return _BADGE_CLS


class FloatingOverlay:
    def __init__(self, AppKit, AppHelper) -> None:
        self._AppKit = AppKit
        self._AppHelper = AppHelper
        self._panel = None
        self._content = None
        self._badge = None
        self._label = None
        self._seq = 0

    def _ensure(self) -> None:
        if self._panel is not None:
            return
        AK = self._AppKit
        badge_cls = _get_pulse_badge_cls(AK)
        p = AK.NSPanel.alloc().initWithContentRect_styleMask_backing_defer_(
            AK.NSMakeRect(0, 0, 560, 48),
            AK.NSWindowStyleMaskBorderless | AK.NSWindowStyleMaskNonactivatingPanel,
            AK.NSBackingStoreBuffered,
            False,
        )
        p.setLevel_(AK.NSPopUpMenuWindowLevel)
        p.setOpaque_(False)
        p.setBackgroundColor_(AK.NSColor.clearColor())
        p.setHasShadow_(True)
        p.setIgnoresMouseEvents_(True)
        p.setCollectionBehavior_(
            AK.NSWindowCollectionBehaviorCanJoinAllSpaces | AK.NSWindowCollectionBehaviorStationary
        )
        cv = AK.NSBox.alloc().initWithFrame_(AK.NSMakeRect(0, 0, 560, 48))
        cv.setBoxType_(AK.NSBoxCustom)
        cv.setBorderType_(AK.NSLineBorder)
        cv.setTitlePosition_(AK.NSNoTitle)
        cv.setCornerRadius_(24.0)
        cv.setBorderWidth_(1.2)
        cv.setContentViewMargins_(AK.NSMakeSize(0.0, 0.0))
        # 温润亚麻青瓷磨砂悬浮胶囊（极简纸白 + 青瓷细描边）
        cv.setFillColor_(AK.NSColor.colorWithCalibratedRed_green_blue_alpha_(0.976, 0.972, 0.958, 0.94))
        cv.setBorderColor_(AK.NSColor.colorWithCalibratedRed_green_blue_alpha_(0.13, 0.48, 0.37, 0.28))
        badge = badge_cls.alloc().initWithFrame_(AK.NSMakeRect(12, 10, 40, 40))
        cv.addSubview_(badge)
        lbl = AK.NSTextField.labelWithString_("")
        lbl.setFrame_(AK.NSMakeRect(64, 15, 554, 28))
        lbl.setUsesSingleLineMode_(False)
        lbl.setFont_(AK.NSFont.systemFontOfSize_weight_(16.5, AK.NSFontWeightMedium))
        lbl.setTextColor_(AK.NSColor.colorWithCalibratedRed_green_blue_alpha_(0.11, 0.13, 0.12, 1.0))
        lbl.cell().setWraps_(True)
        lbl.cell().setLineBreakMode_(AK.NSLineBreakByWordWrapping)
        lbl.cell().setTruncatesLastVisibleLine_(True)
        lbl.setMaximumNumberOfLines_(8)
        cv.addSubview_(lbl)
        p.setContentView_(cv)
        self._panel, self._content, self._badge, self._label = p, cv, badge, lbl

        def _anim_loop():
            while True:
                time.sleep(0.08)
                try:
                    if self._panel is not None and self._panel.isVisible():
                        self._AppHelper.callAfter(self._badge.tickAnim)
                except Exception:
                    pass

        threading.Thread(target=_anim_loop, daemon=True).start()

    def show(self, text: str, max_sec: float = 95.0) -> None:
        self._seq += 1
        cur = self._seq

        def _do():
            self._ensure()
            AK = self._AppKit
            kind, level, clean = parse_overlay_state(text)
            self._badge.setKind_level_(kind, level)
            self._label.setStringValue_(clean)
            w = 640.0
            text_w = w - 84.0
            measured = self._label.cell().cellSizeForBounds_(AK.NSMakeRect(0.0, 0.0, text_w, 240.0))
            raw_h = max(20.0, min(240.0, float(measured.height)))
            h = max(60.0, min(276.0, raw_h + 26.0))
            is_multi = raw_h > 30.0
            self._content.setCornerRadius_(20.0 if is_multi else h / 2.0)
            self._content.setFrame_(AK.NSMakeRect(0.0, 0.0, w, h))
            self._content.layoutSubtreeIfNeeded()
            inner_h = float(self._content.contentView().bounds().size.height)
            if inner_h <= 0.0:
                inner_h = h - 2.4
            if is_multi:
                pad_v = max(11.0, (inner_h - raw_h) / 2.0)
                badge_y = max(10.0, inner_h - 10.0 - 40.0)
                label_y = pad_v
            else:
                badge_y = (inner_h - 40.0) / 2.0
                label_y = (inner_h - raw_h) / 2.0 - 1.0
            self._badge.setFrame_(AK.NSMakeRect(11.0, badge_y, 40.0, 40.0))
            self._label.setFrame_(AK.NSMakeRect(63.0, label_y, text_w, raw_h + 2.0))
            mouse_pt = AK.NSEvent.mouseLocation()
            scr = None
            for cand in AK.NSScreen.screens() or []:
                if AK.NSPointInRect(mouse_pt, cand.frame()):
                    scr = cand
                    break
            scr = scr or AK.NSScreen.mainScreen()
            if scr is not None:
                vf = scr.visibleFrame()
                x = vf.origin.x + (vf.size.width - w) / 2.0
                y = vf.origin.y + 42.0
                self._panel.setFrame_display_(AK.NSMakeRect(x, y, w, h), True)
            self._panel.orderFrontRegardless()

        self._AppHelper.callAfter(_do)
        if max_sec > 0:
            def _guard():
                time.sleep(max_sec)
                if self._seq == cur:
                    self.hide()

            threading.Thread(target=_guard, daemon=True).start()

    def flash(self, text: str, sec: float = 1.2) -> None:
        self.show(text, max_sec=max(0.3, float(sec)))

    def hide(self) -> None:
        self._seq += 1

        def _do():
            if self._panel is not None:
                self._panel.orderOut_(None)

        self._AppHelper.callAfter(_do)


def _overlay_show(msg: str, max_sec: float = 95.0) -> None:
    if _overlay is not None:
        _overlay.show(msg, max_sec=max_sec)


def _overlay_flash(msg: str, sec: float = 1.2) -> None:
    if _overlay is not None:
        _overlay.flash(msg, sec=sec)


def _overlay_hide() -> None:
    if _overlay is not None:
        _overlay.hide()


def _trigger_ui_refresh() -> None:
    if _ui_refresh is not None:
        with contextlib.suppress(Exception):
            _ui_refresh()


def _volume_bars(rms: float) -> str:
    levels = "▁▂▃▄▅▆▇"
    idx = min(len(levels) - 1, int(math.log1p(max(0.0, rms) / 25.0) * 1.9))
    return levels[max(0, idx - 1)] + levels[idx] + levels[max(0, idx - 1)]


# ── 单次语音会话：直连绕代理 + 20s 预热池 + 60ms 极速发包 + 异步顺序收尾 ──
class StandaloneRecorder:
    def __init__(self) -> None:
        self._stop_evt = threading.Event()
        self._cancel_evt = threading.Event()
        self._silent_cancel = False
        self._thread: threading.Thread | None = None
        self._session_gen = 0
        self._delivery_cond = threading.Condition()
        self._next_ticket = 0
        self._serving_ticket = 0

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._session_gen += 1
        cur_gen = self._session_gen
        self._stop_evt.clear()
        self._cancel_evt.clear()
        self._silent_cancel = False
        self._thread = threading.Thread(target=self._run, args=(cur_gen,), daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_evt.set()

    def cancel(self, *, silent: bool = False) -> None:
        self._silent_cancel = bool(silent)
        self._cancel_evt.set()
        self._stop_evt.set()

    def _acquire_delivery_ticket(self) -> int:
        with self._delivery_cond:
            t = self._next_ticket
            self._next_ticket += 1
            return t

    def _wait_delivery_turn(self, ticket: int) -> None:
        with self._delivery_cond:
            while ticket > self._serving_ticket:
                self._delivery_cond.wait(timeout=0.5)

    def _release_delivery_turn(self, ticket: int) -> None:
        with self._delivery_cond:
            if ticket == self._serving_ticket:
                self._serving_ticket += 1
                self._delivery_cond.notify_all()

    def _finalize_async(
        self,
        *,
        ticket: int,
        own_gen: int,
        ws,
        recv_t: threading.Thread,
        latest_partial: list[str],
        err_holder: list[str],
        eff_profile: str,
        t_stop: float,
        ws_ms: int,
    ) -> None:
        def _can_touch_overlay() -> bool:
            return self._session_gen == own_gen and not STATE.get("recording")

        overlay_settled = False
        try:
            recv_t.join(timeout=3.2 if latest_partial[0] else 4.8)
            asr_ms = int((time.monotonic() - t_stop) * 1000)
            raw_text = latest_partial[0].strip()
            if not raw_text:
                overlay_settled = True
                if _can_touch_overlay():
                    if err_holder[0]:
                        _overlay_flash(f"[warn] {err_holder[0][:60]}", sec=3.0)
                    else:
                        _overlay_hide()
                return

            t_clean = time.monotonic()
            cleaned, used_llm = clean_local_text(
                raw_text,
                polish_mode=STATE["polish"],
                audio_profile=eff_profile,
            )
            clean_ms = int((time.monotonic() - t_clean) * 1000)
            final_txt, auto_send = extract_send_command(cleaned)
            if final_txt:
                with contextlib.suppress(Exception):
                    from avi import dictionary as _dict_mod
                    final_txt = _dict_mod.format_output_text(
                        final_txt,
                        punctuation_mode=str(STATE.get("punctuation_mode") or "all"),
                        spacing_mode=str(STATE.get("spacing_mode") or "keep"),
                    )

            self._wait_delivery_turn(ticket)
            overlay_settled = True
            if final_txt:
                recents = [final_txt] + [x for x in STATE["recent_texts"] if x != final_txt]
                STATE["recent_texts"] = recents[:5]
                threading.Thread(target=_update_local_domain_scores, args=(final_txt,), daemon=True).start()
            if final_txt or auto_send:
                t_type = time.monotonic()
                ok = type_text_direct(final_txt, press_enter=auto_send)
                if ok and final_txt and not auto_send:
                    _record_standalone_undo_raw(raw_text, final_txt)
                    _, lobserver = _get_standalone_learner()
                    if lobserver is not None:
                        lobserver.watch_after_insert(final_txt, window_sec=45.0)
                type_ms = int((time.monotonic() - t_type) * 1000)
                total_ms = int((time.monotonic() - t_stop) * 1000)
                print(
                    f"[AVI] 完成: {len(final_txt)}字 握手={ws_ms}ms 尾字={asr_ms}ms "
                    f"清洗={clean_ms}ms 上屏={type_ms}ms 总尾延迟={total_ms}ms ({'LLM' if used_llm else '秒出'})",
                    flush=True,
                )
                if _can_touch_overlay():
                    if ok:
                        _overlay_flash(f"[ok] {final_txt}" if final_txt else "[sent] 已发送", sec=1.0)
                    else:
                        _overlay_flash("[warn] 已复制到剪贴板(Cmd+V) · 请在菜单栏开启辅助功能权限", sec=2.6)
            elif _can_touch_overlay():
                _overlay_hide()
        except Exception as e:
            self._wait_delivery_turn(ticket)
            overlay_settled = True
            if latest_partial[0]:
                fb = latest_partial[0].strip()
                ok = type_text_direct(fb)
                if _can_touch_overlay():
                    _overlay_flash(f"[ok] {fb}" if ok else "[warn] 已复制到剪贴板(Cmd+V)", sec=1.2)
            elif _can_touch_overlay():
                _overlay_flash(f"[warn] 识别异常: {e}", sec=2.6)
        finally:
            self._release_delivery_turn(ticket)
            if not overlay_settled and _can_touch_overlay():
                _overlay_hide()
            if ws is not None:
                with contextlib.suppress(Exception):
                    ws.close()

    def _run(self, own_gen: int = 0) -> None:
        STATE["recording"] = True
        _trigger_ui_refresh()
        if not has_volc_credentials():
            _overlay_flash("[warn] 请先点顶部 Brisa 图标 →「配置我的 API Key」填写火山引擎密钥", sec=3.2)
            STATE["recording"] = False
            _trigger_ui_refresh()
            return

        q_pcm: queue.Queue[bytes] = queue.Queue(maxsize=220)
        mic_low = str(STATE.get("mic_name") or "").lower()
        init_prof = "headset_bt" if any(k in mic_low for k in _BT_HINTS) else "builtin_mic"
        agc = WhisperAGC(profile=init_prof)
        latest_partial = [""]
        last_rms = [0.0]
        err_holder = [""]
        overlay_settled = [False]
        is_bt_mic = False
        handed_off = False
        t_start = time.monotonic()

        def _hint_text() -> str:
            if STATE.get("locked") or STATE.get("trigger_mode") == "toggle":
                return f"持续输入中（再按一下 {ptt_key_short_label()} 结束 · Esc 取消）"
            return "正在聆听（直连极速 · 松手落字 · Esc 取消）"

        def _audio_cb(raw: bytes):
            boosted, rms = agc.process(raw)
            last_rms[0] = rms
            with contextlib.suppress(queue.Full):
                q_pcm.put_nowait(boosted)

        _overlay_show(f"[listen] ▁▂▁  {_hint_text()}")
        ws = None
        mic_acquired = False
        try:
            # 并行抢跑：主线程先开麦，后台子线程 0ms 认领/建连火山通道（强制 proxy=None 直连国内）
            ws_box: list = [None, None]

            def _open_ws():
                try:
                    ws_box[0] = _VOLC_POOL.claim_or_open()
                except Exception as exc:
                    ws_box[1] = exc

            ws_t = threading.Thread(target=_open_ws, daemon=True)
            ws_t.start()

            try:
                pre_frames = _MIC_MGR.acquire(_audio_cb)
                mic_acquired = True
                actual_low = str(STATE.get("mic_name") or "").lower()
                is_bt_mic = any(k in actual_low for k in _BT_HINTS)
                if is_bt_mic and agc.profile != "headset_bt":
                    agc = WhisperAGC(profile="headset_bt")
                elif not is_bt_mic and agc.profile != "builtin_mic":
                    agc = WhisperAGC(profile="builtin_mic")
                for pf in pre_frames:
                    _audio_cb(pf)
            except Exception:
                overlay_settled[0] = True
                _overlay_flash("⚠️ 无法打开麦克风，请在系统设置 → 隐私 → 麦克风 中允许 AVI", sec=3.6)
                with contextlib.suppress(Exception):
                    subprocess.Popen(
                        ["/usr/bin/open", "x-apple.systempreferences:com.apple.preference.security?Privacy_Microphone"],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                    )
                return

            ws_t.join(timeout=5.0)
            ws_ms = int((time.monotonic() - t_start) * 1000)
            if ws_box[1] is not None or ws_box[0] is None:
                raise RuntimeError(str(ws_box[1] or "连接火山引擎超时"))
            ws = ws_box[0]

            recv_done = threading.Event()

            def _recv():
                try:
                    while True:
                        try:
                            raw_msg = ws.recv(timeout=0.35)
                        except (TimeoutError, socket.timeout):
                            if recv_done.is_set():
                                break
                            continue
                        except Exception:
                            break
                        if not isinstance(raw_msg, bytes):
                            continue
                        try:
                            resp = _volc_parse_response(raw_msg)
                        except Exception:
                            continue
                        if resp.get("message_type") == 0b1111:
                            err_holder[0] = str(resp.get("error_msg") or "火山识别鉴权或服务异常")
                            break
                        txt = ((resp.get("payload") or {}).get("result") or {}).get("text", "")
                        if txt and txt != latest_partial[0]:
                            latest_partial[0] = txt
                            if not self._stop_evt.is_set() and self._session_gen == own_gen:
                                _overlay_show(f"🎙 {_volume_bars(last_rms[0])}  {txt}")
                        if resp.get("is_last"):
                            break
                finally:
                    recv_done.set()

            recv_t = threading.Thread(target=_recv, daemon=True)
            recv_t.start()

            buf = bytearray()
            last_meter = 0.0
            while not self._stop_evt.is_set():
                try:
                    chunk = q_pcm.get(timeout=0.03)
                    buf.extend(chunk)
                    if len(buf) >= 1920:  # 60ms 极速包
                        ws.send(_volc_audio_packet(bytes(buf), is_last=False))
                        buf.clear()
                except queue.Empty:
                    pass
                now_m = time.monotonic()
                if now_m - last_meter > 0.11:
                    last_meter = now_m
                    _overlay_show(f"[listen] {_volume_bars(last_rms[0])}  {latest_partial[0] or _hint_text()}")

            if self._cancel_evt.is_set():
                overlay_settled[0] = True
                if self._silent_cancel:
                    _overlay_hide()
                else:
                    _overlay_flash("[cancel] 已取消", sec=0.8)
                return

            # 排空尾音并立即发送 is_last=True，随后立刻交棒异步收尾，0 等待放行下一句！
            while True:
                try:
                    buf.extend(q_pcm.get_nowait())
                except queue.Empty:
                    break
            tail = bytes(buf) if buf else (b"\x00" * (SAMPLE_RATE * 2 // 50))
            buf.clear()
            t_stop = time.monotonic()
            with contextlib.suppress(Exception):
                ws.send(_volc_audio_packet(tail, is_last=True))

            if latest_partial[0]:
                _overlay_show(f"[polish] 整理中：{latest_partial[0]}", max_sec=8.0)

            if is_bt_mic:
                eff_profile = "headset_bt"
            elif agc.is_whisper_utterance():
                eff_profile = "builtin_whisper"
            else:
                eff_profile = "builtin_mic"

            ticket = self._acquire_delivery_ticket()
            handed_off = True
            overlay_settled[0] = True
            threading.Thread(
                target=self._finalize_async,
                kwargs={
                    "ticket": ticket,
                    "own_gen": own_gen,
                    "ws": ws,
                    "recv_t": recv_t,
                    "latest_partial": latest_partial,
                    "err_holder": err_holder,
                    "eff_profile": eff_profile,
                    "t_stop": t_stop,
                    "ws_ms": ws_ms,
                },
                daemon=True,
            ).start()
        except Exception as e:
            overlay_settled[0] = True
            if latest_partial[0] and not self._cancel_evt.is_set():
                fb = latest_partial[0].strip()
                ok = type_text_direct(fb)
                _overlay_flash(f"[ok] {fb}" if ok else "[warn] 已复制到剪贴板(Cmd+V)", sec=1.2)
            else:
                _overlay_flash(f"[warn] 识别异常: {e}", sec=2.6)
        finally:
            if not overlay_settled[0]:
                _overlay_hide()
            if ws is not None and not handed_off:
                with contextlib.suppress(Exception):
                    ws.close()
            if mic_acquired:
                _MIC_MGR.release(idle_close_sec=2.2)
            # 刚松手立即抢跑预热下一条火山直连通道（20s 有效，连说 0ms 握手）
            _VOLC_POOL.schedule_prewarm()
            STATE["recording"] = False
            STATE["locked"] = False
            self._thread = None
            _trigger_ui_refresh()


class StandalonePttStateMachine:
    """支持「长按 + 免按双独立快捷键 · 免按按任意键结束 · Esc 取消」的纯状态机。"""

    def __init__(self) -> None:
        self.key_down = False
        self.toggle_down = False
        self.down_ts = 0.0
        self.last_tap_ts = 0.0
        self.locked = False
        self.esc_was_recent = False
        self.combo_during_down = False

    def step(
        self,
        *,
        ptt_active: bool,
        now: float,
        trigger_mode: str = "hold",
        other_key_recent: bool = False,
        esc_recent: bool = False,
        toggle_active: bool = False,
        any_key_finish: bool = False,
    ) -> list[str]:
        """推进一帧按键状态，返回要执行的动作列表（start / stop / cancel / cancel_silent）。"""
        actions: list[str] = []
        mode = trigger_mode if trigger_mode in TRIGGER_MODE_LABELS else "hold"

        # 0. 免按持续输入中：按任意非 Esc 键立即正常结束并上屏（对齐豆包免按体验）
        if self.locked and any_key_finish and not ptt_active and not toggle_active:
            self.locked = False
            self.combo_during_down = False
            actions.append("stop")
            return actions

        # 1. 录音中按 Esc 取消
        if esc_recent and (self.key_down or self.locked):
            if not self.esc_was_recent and (self.locked or (now - self.down_ts) > 0.15):
                self.esc_was_recent = True
                self.locked = False
                self.combo_during_down = False
                actions.append("cancel")
                return actions
        elif not esc_recent:
            self.esc_was_recent = False

        # 2. 独立「免按模式」快捷键（可与长按快捷键同时独立绑定）
        if toggle_active and not self.toggle_down:
            self.toggle_down = True
            if self.locked:
                self.locked = False
                actions.append("stop")
            else:
                self.locked = True
                actions.append("start")
            return actions
        elif not toggle_active and self.toggle_down:
            self.toggle_down = False

        if mode == "toggle":
            if ptt_active and not self.key_down:
                self.key_down = True
                self.down_ts = now
                self.combo_during_down = False
                if self.locked:
                    # 持续输入中再按一下 -> 结束并上屏
                    self.locked = False
                    actions.append("stop")
                else:
                    # 单击按下即抢跑开麦并进入持续输入态（松手不中断）
                    self.locked = True
                    actions.append("start")
            elif ptt_active and self.key_down:
                # 若按住 Option 期间按了其他普通键（组合快捷键如 Option+C），静默取消本次误触
                if other_key_recent and self.locked and (now - self.down_ts) < 0.8:
                    self.combo_during_down = True
                    self.locked = False
                    actions.append("cancel_silent")
            elif not ptt_active and self.key_down:
                self.key_down = False
                if self.combo_during_down:
                    self.combo_during_down = False
                # 正常单击松手后保持 locked=True 持续收音，直到再次单击或按 Esc
            return actions

        # 默认 hold 模式：按住说话、松手出字；连按两下 (<0.35s) 锁定持续输入
        if ptt_active and not self.key_down:
            self.key_down = True
            self.down_ts = now
            if self.locked:
                self.locked = False
                actions.append("stop")
            elif now - self.last_tap_ts < 0.35:
                self.locked = True
                actions.append("start")
            else:
                actions.append("start")
        elif not ptt_active and self.key_down:
            self.key_down = False
            held = now - self.down_ts
            if not self.locked:
                if held < 0.14:
                    self.last_tap_ts = now
                    actions.append("cancel_silent")
                else:
                    actions.append("stop")
        return actions


def ptt_loop(rec: StandaloneRecorder) -> None:
    sm = StandalonePttStateMachine()
    prev_any_seq = _tap_anykey_stop_seq
    prev_esc_seq = _tap_esc_seq
    while True:
        time.sleep(0.015)
        if _cg is None:
            continue
        flags = int(_cg.CGEventSourceFlagsState(1))
        ptt_active = is_ptt_key_pressed(flags, STATE["ptt_key"])
        tkey = STATE.get("toggle_key") or "off"
        toggle_active = (
            is_ptt_key_pressed(flags, tkey)
            if (tkey != "off" and tkey != STATE["ptt_key"])
            else False
        )
        cur_any_seq = _tap_anykey_stop_seq
        cur_esc_seq = _tap_esc_seq
        any_key_finish = cur_any_seq != prev_any_seq
        tap_esc = cur_esc_seq != prev_esc_seq
        prev_any_seq = cur_any_seq
        prev_esc_seq = cur_esc_seq

        key_down_recent = _cg.CGEventSourceSecondsSinceLastEventType(1, 10) < 0.05
        mode = STATE.get("trigger_mode") or "hold"
        if mode == "toggle":
            esc_recent = tap_esc or (key_down_recent and not ptt_active and not any_key_finish)
            other_key_recent = key_down_recent and ptt_active
        else:
            esc_recent = tap_esc or (key_down_recent and not sm.locked)
            other_key_recent = False

        actions = sm.step(
            ptt_active=ptt_active,
            now=time.monotonic(),
            trigger_mode=mode,
            other_key_recent=other_key_recent,
            esc_recent=esc_recent,
            toggle_active=toggle_active,
            any_key_finish=any_key_finish,
        )
        STATE["locked"] = sm.locked
        for act in actions:
            if act == "start":
                rec.start()
            elif act == "stop":
                rec.stop()
            elif act == "cancel":
                rec.cancel()
            elif act == "cancel_silent":
                rec.cancel(silent=True)


def _build_golden_pulse_icon(AppKit):
    """绘制方案 1『圆角方块镂空微风』2x Retina 模板图标（与应用程序 Brisa.app 轮廓一致，自动适配浅/深色菜单栏）。"""
    try:
        rep = AppKit.NSBitmapImageRep.alloc().initWithBitmapDataPlanes_pixelsWide_pixelsHigh_bitsPerSample_samplesPerPixel_hasAlpha_isPlanar_colorSpaceName_bytesPerRow_bitsPerPixel_(
            None,
            36,
            36,
            8,
            4,
            True,
            False,
            AppKit.NSCalibratedRGBColorSpace,
            0,
            0,
        )
        rep.setSize_((18.0, 18.0))
        ctx = AppKit.NSGraphicsContext.graphicsContextWithBitmapImageRep_(rep)
        if ctx is None:
            return None
        AppKit.NSGraphicsContext.saveGraphicsState()
        AppKit.NSGraphicsContext.setCurrentContext_(ctx)
        try:
            ctx.setShouldAntialias_(True)
            ctx.setImageInterpolation_(AppKit.NSImageInterpolationHigh)
            AppKit.NSColor.blackColor().set()
            sq = AppKit.NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(
                AppKit.NSMakeRect(1.0, 1.0, 16.0, 16.0), 3.84, 3.84
            )
            sq.fill()

            ctx.setCompositingOperation_(AppKit.NSCompositingOperationClear)
            AppKit.NSColor.clearColor().set()
            wx = 1.0 + 16.0 * 0.06
            wy = 1.0 + 16.0 * 0.06
            wsize = 16.0 * 0.88
            s = wsize / 36.0
            for pts, lw in (
                ([(8.2, 11.4), (14.4, 8.2), (22.0, 13.0), (28.2, 10.2)], 2.5),
                ([(5.6, 18.2), (13.2, 14.2), (23.0, 21.6), (30.6, 17.4)], 2.9),
                ([(8.2, 25.0), (14.4, 22.0), (21.6, 26.8), (27.6, 24.0)], 2.5),
            ):
                p = AppKit.NSBezierPath.bezierPath()
                p.setLineCapStyle_(AppKit.NSLineCapStyleRound)
                p.setLineJoinStyle_(AppKit.NSLineJoinStyleRound)
                p.setLineWidth_(lw * s * 1.18)
                p0 = AppKit.NSMakePoint(wx + pts[0][0] * s, wy + (36.0 - pts[0][1]) * s)
                p1 = AppKit.NSMakePoint(wx + pts[1][0] * s, wy + (36.0 - pts[1][1]) * s)
                p2 = AppKit.NSMakePoint(wx + pts[2][0] * s, wy + (36.0 - pts[2][1]) * s)
                p3 = AppKit.NSMakePoint(wx + pts[3][0] * s, wy + (36.0 - pts[3][1]) * s)
                p.moveToPoint_(p0)
                p.curveToPoint_controlPoint1_controlPoint2_(p3, p1, p2)
                p.stroke()
        finally:
            AppKit.NSGraphicsContext.restoreGraphicsState()

        img = AppKit.NSImage.alloc().initWithSize_((18.0, 18.0))
        img.addRepresentation_(rep)
        img.setTemplate_(True)
        return img
    except Exception:
        return None


def sync_app_bundle_icon(AppKit, AppHelper) -> None:
    if not os.path.exists(ICON_PNG_PATH):
        return

    def _apply():
        try:
            img = AppKit.NSImage.alloc().initWithContentsOfFile_(ICON_PNG_PATH)
            if img is None:
                return
            # 注意：只设置运行态 App 图标，绝不调用 NSWorkspace.setIcon_forFile_options_ 改写 AVI.app 目录，
            # 否则会写入隐藏 Icon\r 破坏代码签名，导致 macOS 拒绝在「辅助功能」列表中自动显示 AVI！
            AppKit.NSApp().setApplicationIconImage_(img)
        except Exception:
            pass

    AppHelper.callAfter(_apply)


def _install_edit_menu(AppKit) -> None:
    """为无 Dock 栏的菜单栏 App 注册标准 Edit 主菜单，确保配置弹窗里 Cmd+V/C/X/A 完美可用。"""
    try:
        main_menu = AppKit.NSMenu.alloc().init()
        edit_holder = AppKit.NSMenuItem.alloc().initWithTitle_action_keyEquivalent_("Edit", None, "")
        edit_menu = AppKit.NSMenu.alloc().initWithTitle_("Edit")
        for title, action, key in (
            ("剪切", "cut:", "x"),
            ("复制", "copy:", "c"),
            ("粘贴", "paste:", "v"),
            ("全选", "selectAll:", "a"),
        ):
            mi = AppKit.NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(title, action, key)
            edit_menu.addItem_(mi)
        edit_holder.setSubmenu_(edit_menu)
        main_menu.addItem_(edit_holder)
        AppKit.NSApp().setMainMenu_(main_menu)
    except Exception:
        pass


def run_app() -> None:
    global _overlay, _ui_refresh
    import AppKit
    from PyObjCTools import AppHelper

    load_config()
    app = AppKit.NSApplication.sharedApplication()
    app.setActivationPolicy_(AppKit.NSApplicationActivationPolicyAccessory)
    _install_edit_menu(AppKit)
    bar = AppKit.NSStatusBar.systemStatusBar()
    item = bar.statusItemWithLength_(AppKit.NSVariableStatusItemLength)
    with contextlib.suppress(Exception):
        item.setAutosaveName_("AVIStandaloneStatusItem")
        item.setVisible_(True)
    icon_img = _build_golden_pulse_icon(AppKit)

    _overlay = FloatingOverlay(AppKit, AppHelper)
    rec = StandaloneRecorder()

    class Delegate(AppKit.NSObject):
        def refresh(self):
            btn = item.button()
            if btn is not None:
                if icon_img is not None:
                    btn.setImage_(icon_img)
                    btn.setImagePosition_(AppKit.NSImageLeft)
                    btn.setToolTip_("Brisa 微风语音输入")
                    btn.setTitle_(" ●" if STATE["recording"] else "")
                else:
                    btn.setTitle_("Brisa ●" if STATE["recording"] else "Brisa")
            STATE["acc_ok"] = check_acc()
            if has_volc_credentials():
                ds_tag = " · DeepSeek 已配" if STATE.get("deepseek_api_key") else " · 0ms 本地词库"
                mic_tag = " · 机身麦护航" if STATE.get("routed_builtin_for_hifi") else ""
                self.status_mi.setTitle_(f"● 直连就绪{ds_tag}{mic_tag}")
            else:
                self.status_mi.setTitle_("○ 尚未配置 API Key（点击填写）")
            if STATE["acc_ok"]:
                self.acc_mi.setHidden_(True)
            else:
                self.acc_mi.setTitle_("开启自动敲字权限（点此去授权）…")
                self.acc_mi.setHidden_(False)

            self.recent_sub.removeAllItems()
            recents = list(STATE.get("recent_texts") or [])
            self.recent_root.setTitle_(f"最近语音（{len(recents)}）" if recents else "最近语音")
            if not recents:
                empty_mi = AppKit.NSMenuItem.alloc().initWithTitle_action_keyEquivalent_("（本次尚未识别）", None, "")
                empty_mi.setEnabled_(False)
                self.recent_sub.addItem_(empty_mi)
            else:
                for txt in recents[:5]:
                    preview = txt if len(txt) <= 26 else (txt[:26] + "…")
                    mi = AppKit.NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(preview, "copyRecent:", "")
                    mi.setTarget_(self)
                    mi.setRepresentedObject_(txt)
                    self.recent_sub.addItem_(mi)

        def copyRecent_(self, sender):
            txt = str(sender.representedObject() or "")
            if txt:
                with contextlib.suppress(Exception):
                    subprocess.run(["pbcopy"], input=txt.encode("utf-8"), timeout=2)
                _overlay_flash("[ok] 已复制到剪贴板，Cmd+V 粘贴即可", sec=1.6)

        def openSettings_(self, sender):
            url = open_settings_window()
            if not url:
                self.openOnboarding_(sender)

        def openOnboarding_(self, sender):
            url = open_onboarding_wizard()
            if not url:
                self.promptKeys_(sender)

        def promptKeys_(self, sender):
            AppKit.NSApp().activateIgnoringOtherApps_(True)
            alert = AppKit.NSAlert.alloc().init()
            alert.setMessageText_(f"Brisa 微风 v{APP_VERSION} · 配置我的 API Key")
            alert.setInformativeText_(
                "密钥仅保存在你本机（~/.avi_standalone_config.json），语音 100% 直连你自己的账号，绝不经过第三方中转："
            )
            alert.addButtonWithTitle_("保存并测试连接")
            alert.addButtonWithTitle_("取消")

            box = AppKit.NSView.alloc().initWithFrame_(AppKit.NSMakeRect(0, 0, 360, 148))
            specs = [
                (122, "火山引擎 APP ID（必填）：", STATE.get("volc_app_id") or "", "例：1234567890"),
                (70, "火山引擎 Access Token（必填）：", STATE.get("volc_access_token") or "", "在火山语音控制台复制 Access Token"),
                (18, "DeepSeek API Key（可选，留空即 0ms 本地词库）：", STATE.get("deepseek_api_key") or "", "sk-...（选填，用于长句智能润色）"),
            ]
            fields = []
            for y_lbl, title, cur_val, ph in specs:
                lbl = AppKit.NSTextField.labelWithString_(title)
                lbl.setFrame_(AppKit.NSMakeRect(0, y_lbl, 360, 18))
                lbl.setFont_(AppKit.NSFont.systemFontOfSize_(12.0))
                box.addSubview_(lbl)
                tf = AppKit.NSTextField.alloc().initWithFrame_(AppKit.NSMakeRect(0, y_lbl - 26, 360, 24))
                tf.setStringValue_(cur_val)
                tf.setPlaceholderString_(ph)
                box.addSubview_(tf)
                fields.append(tf)

            alert.setAccessoryView_(box)
            alert.window().setInitialFirstResponder_(fields[0])
            if alert.runModal() == AppKit.NSAlertFirstButtonReturn:
                STATE["volc_app_id"] = str(fields[0].stringValue() or "").strip()
                STATE["volc_access_token"] = str(fields[1].stringValue() or "").strip()
                STATE["deepseek_api_key"] = str(fields[2].stringValue() or "").strip()
                save_config()
                self.refresh()
                _overlay_show("[polish] 正在验证火山引擎直连…", max_sec=8.0)

                def _check():
                    ok, msg = test_volc_credentials(STATE["volc_app_id"], STATE["volc_access_token"])
                    if ok:
                        _VOLC_POOL.schedule_prewarm()
                        act_tip = "单击" if STATE.get("trigger_mode") == "toggle" else "按住"
                        _overlay_flash(f"[ok] {msg} {act_tip}【{ptt_key_short_label()}】即可说话", sec=3.0)
                    else:
                        _overlay_flash(f"[warn] {msg}", sec=3.8)
                    _trigger_ui_refresh()

                threading.Thread(target=_check, daemon=True).start()

        def selectPttKey_(self, sender):
            code = str(sender.representedObject())
            if code in PTT_KEY_LABELS:
                STATE["ptt_key"] = code
                save_config()
                self.refresh()
                _overlay_flash(f"[ok] 快捷键已切换为【{ptt_key_short_label(code)}】，立即生效", sec=2.2)

        def selectTriggerMode_(self, sender):
            code = str(sender.representedObject())
            if code in TRIGGER_MODE_LABELS:
                STATE["trigger_mode"] = code
                save_config()
                self.refresh()
                if code == "toggle":
                    _overlay_flash(
                        f"[ok] 已切为单击持续输入：按一下【{ptt_key_short_label()}】开始，再按一下结束",
                        sec=2.8,
                    )
                else:
                    _overlay_flash(
                        f"[ok] 已切为按住说话：按住【{ptt_key_short_label()}】说话、松手出字",
                        sec=2.4,
                    )

        def selectDomain_(self, sender):
            STATE["domain"] = str(sender.representedObject())
            save_config()
            self.refresh()

        def selectPolish_(self, sender):
            STATE["polish"] = str(sender.representedObject())
            save_config()
            self.refresh()

        def selectMicPolicy_(self, sender):
            code = str(sender.representedObject())
            if code in MIC_POLICY_KEYS or code.startswith("device:"):
                STATE["mic_policy"] = code
                save_config()
                _MIC_MGR.release(idle_close_sec=0.05)
                self.refresh()
                lbl = code[len("device:") :] if code.startswith("device:") else dict(MIC_POLICIES).get(code, code)
                _overlay_flash(f"[ok] 麦克风已切为：{lbl}", sec=2.2)

        def toggleAutostart_(self, sender):
            target = not is_login_autostart_enabled()
            ok = set_login_autostart(target)
            self.refresh()
            if ok:
                _overlay_flash("[ok] 已开启开机自动启动" if target else "[ok] 已关闭开机自动启动", sec=2.0)

        def grantAcc_(self, sender):
            request_acc()
            self.refresh()
            if check_acc():
                _overlay_flash("[ok] 自动敲字权限已就绪，直接按快捷键说话即可", sec=2.2)
                return
            AppKit.NSApp().activateIgnoringOtherApps_(True)
            alert = AppKit.NSAlert.alloc().init()
            alert.setMessageText_("开启自动敲字权限（只需 10 秒）")
            alert.setInformativeText_(
                "系统已为你打开「隐私与安全性 → 辅助功能」：\n\n"
                "• 如果列表里已有【Brisa】，直接把右侧开关拨蓝即可；\n"
                "• 如果列表里没看到 Brisa：点设置窗口最左下角的【+】号 → 左侧点「应用程序」→ 选中【Brisa】点打开 → 拨蓝开关。\n\n"
                "（勾完后如仍未生效，点菜单「退出 Brisa」再重新打开一次即可）"
            )
            alert.addButtonWithTitle_("好的，去勾选")
            alert.addButtonWithTitle_("在访达中定位 Brisa.app")
            if alert.runModal() == AppKit.NSAlertSecondButtonReturn:
                app_path = _locate_avi_app_path()
                with contextlib.suppress(Exception):
                    subprocess.Popen(["/usr/bin/open", "-R", app_path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

        def checkUpdate_(self, sender):
            manifest_url = str(STATE.get("update_manifest_url") or DEFAULT_UPDATE_MANIFEST_URL).strip()
            _overlay_show("[polish] 正在检查 Brisa 新版本…", max_sec=10.0)

            def _run_upd():
                ok, msg = check_and_apply_manifest_update(manifest_url)
                _overlay_flash(("[ok] " if ok else "[info] ") + msg, sec=3.5)
                if ok:
                    app_path = _locate_avi_app_path()
                    subprocess.Popen(
                        ["/bin/zsh", "-c", f'sleep 0.9; /usr/bin/open -a "{app_path}"'],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        start_new_session=True,
                    )
                    os._exit(0)

            threading.Thread(target=_run_upd, daemon=True).start()

        def quit_(self, sender):
            AppKit.NSApp().terminate_(None)

    d = Delegate.alloc().init()
    d.status_item = item
    d.icon_img = icon_img
    app.setDelegate_(d)
    _ui_refresh = lambda: AppHelper.callAfter(d.refresh)  # noqa: E731

    menu = AppKit.NSMenu.alloc().init()
    # 1. 状态（点击配置密钥）+ 最近语音
    d.status_mi = AppKit.NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
        "○ 尚未配置 API Key（点击填写）", "promptKeys:", ""
    )
    d.status_mi.setTarget_(d)
    menu.addItem_(d.status_mi)

    d.recent_root = AppKit.NSMenuItem.alloc().initWithTitle_action_keyEquivalent_("最近语音", None, "")
    d.recent_sub = AppKit.NSMenu.alloc().init()
    d.recent_root.setSubmenu_(d.recent_sub)
    menu.addItem_(d.recent_root)

    menu.addItem_(AppKit.NSMenuItem.separatorItem())

    # 2. 所有详细配置统一收口进原生「Brisa 偏好设置」弹窗（快捷键 ⌘,）
    settings_mi = AppKit.NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
        "Brisa 偏好设置…", "openSettings:", ","
    )
    settings_mi.setTarget_(d)
    menu.addItem_(settings_mi)

    cfg_mi = AppKit.NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
        "配置 API Key 与引导…", "openOnboarding:", ""
    )
    cfg_mi.setTarget_(d)
    menu.addItem_(cfg_mi)

    # 3. 权限未就绪时才显示快捷引导入口，就绪后自动隐藏
    d.acc_mi = AppKit.NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
        "开启自动敲字权限（点此去授权）…", "grantAcc:", ""
    )
    d.acc_mi.setTarget_(d)
    menu.addItem_(d.acc_mi)

    d.upd_mi = AppKit.NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
        f"检查更新（Brisa v{APP_VERSION}）…", "checkUpdate:", ""
    )
    d.upd_mi.setTarget_(d)
    menu.addItem_(d.upd_mi)

    menu.addItem_(AppKit.NSMenuItem.separatorItem())
    q_mi = AppKit.NSMenuItem.alloc().initWithTitle_action_keyEquivalent_("退出 Brisa", "quit:", "")
    q_mi.setTarget_(d)
    menu.addItem_(q_mi)

    item.setMenu_(menu)
    d.refresh()

    threading.Thread(target=ptt_loop, args=(rec,), daemon=True).start()
    threading.Thread(target=sync_app_bundle_icon, args=(AppKit, AppHelper), daemon=True).start()
    threading.Thread(target=_market_vocab_sync_loop, daemon=True).start()
    _start_rcmd_tap_suppressor()

    def _startup_guide():
        if not STATE.get("onboarding_done") or not has_volc_credentials():
            url = open_onboarding_wizard()
            if not url and not has_volc_credentials():
                AppHelper.callAfter(lambda: d.promptKeys_(None))
            return
        _VOLC_POOL.schedule_prewarm()
        act_tip = "单击" if STATE.get("trigger_mode") == "toggle" else "按住"
        if check_acc():
            _overlay_flash(f"[ok] Brisa 已就绪 · {act_tip}【{ptt_key_short_label()}】即可直连说话", sec=3.0)
            return
        _overlay_flash(f"[warn] 请在系统设置勾选 Brisa，完成后即可{act_tip}【{ptt_key_short_label()}】输入", sec=4.5)
        AppHelper.callAfter(request_acc)
        for _ in range(150):
            time.sleep(1.2)
            if check_acc():
                _trigger_ui_refresh()
                _overlay_flash(f"[ok] 授权成功 · 现在{act_tip}【{ptt_key_short_label()}】说第一句话试试", sec=3.2)
                return

    def _bg_update_check():
        time.sleep(8.0)
        meta, _ = _fetch_latest_manifest(str(STATE.get("update_manifest_url") or ""))
        if meta and _version_tuple(str(meta.get("version") or "")) > _version_tuple(APP_VERSION):
            lv = str(meta["version"]).strip()
            AppHelper.callAfter(lambda: d.upd_mi.setTitle_(f"发现新版本 Brisa v{lv}（点此一键升级）…"))

    threading.Thread(target=_bg_update_check, daemon=True).start()
    threading.Thread(target=_startup_guide, daemon=True).start()
    AppHelper.runEventLoop()


if __name__ == "__main__":
    if "--test-keys" in sys.argv:
        load_config()
        ok, msg = test_volc_credentials(STATE.get("volc_app_id", ""), STATE.get("volc_access_token", ""))
        print(("OK: " if ok else "FAIL: ") + msg)
        sys.exit(0 if ok else 1)
    run_app()
