"""AVI 独立单机版 · 动态圆泡泡欢迎引导页与本机声音画像引擎（100% 本地运行，零外发、零第三方依赖）。

功能：
  1. 微博/音乐式「漂浮动态圆泡泡云」：12 个带高频关键词的圆泡泡轻轻浮动，点选弹跳点亮，
     实时生成用户的本机声音画像与专属解锁热词数；
  2. 支持手动添加专属高频词（公司名/项目名/同事名）小胶囊；
  3. 三合一顺滑引导：选兴趣泡泡 → 填火山/DeepSeek Key（带一键测速）→ 选快捷键与开辅助功能权限；
  4. 仅监听 127.0.0.1 随机临时端口 + 会话随机 CSRF 令牌，完成后自动安全关闭本地引导服务。
"""

from __future__ import annotations

import contextlib
import html
import json
import secrets
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Callable

# ── 12 个精选动态圆泡泡（每个对应真实行业热词与润色语境）────────────────
TOPIC_BUBBLES: list[dict] = [
    {
        "id": "ai_dev",
        "title": "AI 与编程",
        "keywords": ["DeepSeek", "Python", "Git"],
        "size": "lg",
        "accent": "gold",
        "offset_y": -10,
        "float_dur": 5.8,
        "float_delay": 0.0,
        "persona": "AI 极客",
        "hotwords": [
            "DeepSeek", "Claude", "Cursor", "FastAPI", "Next.js", "TypeScript",
            "Python", "GitHub", "Docker", "Kubernetes", "PostgreSQL", "WebSocket",
            "Agent", "Prompt", "RAG", "Token", "API", "PR", "Commit",
        ],
    },
    {
        "id": "finance",
        "title": "金融投研",
        "keywords": ["PE", "调研纪要", "业绩指引"],
        "size": "lg",
        "accent": "amber",
        "offset_y": 10,
        "float_dur": 6.4,
        "float_delay": -1.4,
        "persona": "硬核投研",
        "hotwords": [
            "DCF", "PE", "ROE", "EBITDA", "EPS", "CapEx", "毛利率", "净利率",
            "调研纪要", "业绩指引", "卖方路演", "一致预期", "估值切换", "一二级市场",
            "港股通", "可转债", "北向资金", "回购",
        ],
    },
    {
        "id": "semiconductor",
        "title": "半导体芯片",
        "keywords": ["CoWoS", "HBM", "光模块"],
        "size": "md",
        "accent": "cyan",
        "offset_y": -14,
        "float_dur": 6.0,
        "float_delay": -2.2,
        "persona": "硬科技玩家",
        "hotwords": [
            "CoWoS", "HBM", "CPO", "光模块", "晶圆厂", "良率", "先进封装",
            "算力卡", "GPU", "ASIC", "台积电", "寒武纪", "中际旭创", "液冷",
        ],
    },
    {
        "id": "robotics_energy",
        "title": "新能源机器人",
        "keywords": ["具身智能", "固态电池", "储能"],
        "size": "md",
        "accent": "emerald",
        "offset_y": 14,
        "float_dur": 6.9,
        "float_delay": -0.8,
        "persona": "前沿制造派",
        "hotwords": [
            "具身智能", "人形机器人", "灵巧手", "谐波减速器", "丝杠", "固态电池",
            "大储", "户储", "逆变器", "光伏", "低空经济", "eVTOL", "智驾",
        ],
    },
    {
        "id": "optics_hw",
        "title": "消费电子硬件",
        "keywords": ["端侧AI", "镜头模组", "供应链"],
        "size": "md",
        "accent": "violet",
        "offset_y": -6,
        "float_dur": 5.5,
        "float_delay": -3.1,
        "persona": "硬件发烧友",
        "hotwords": [
            "端侧AI", "CCM", "潜望镜头", "传感器", "OLED", "折叠屏", "AirPods",
            "良率爬坡", "BOM成本", "供应链", "量产", "消费电子",
        ],
    },
    {
        "id": "biotech",
        "title": "医药生物",
        "keywords": ["ADC", "创新药", "临床三期"],
        "size": "sm",
        "accent": "rose",
        "offset_y": 12,
        "float_dur": 6.2,
        "float_delay": -1.9,
        "persona": "生命科学派",
        "hotwords": [
            "ADC", "GLP-1", "双抗", "创新药", "临床三期", "FDA", "License-out",
            "集采", "医保谈判", "CXO", "管线",
        ],
    },
    {
        "id": "consumer_mkt",
        "title": "消费与营销",
        "keywords": ["ROI", "GMV", "品牌心智"],
        "size": "md",
        "accent": "peach",
        "offset_y": -12,
        "float_dur": 6.6,
        "float_delay": -2.7,
        "persona": "商业操盘手",
        "hotwords": [
            "ROI", "GMV", "复购率", "私域", "种草", "心智", "客单价",
            "投放", "转化漏斗", "直营", "加盟", "渠道库存",
        ],
    },
    {
        "id": "office",
        "title": "职场与纪要",
        "keywords": ["OKR", "周报", "对齐同步"],
        "size": "lg",
        "accent": "gold",
        "offset_y": 6,
        "float_dur": 5.7,
        "float_delay": -0.5,
        "persona": "高效职场人",
        "hotwords": [
            "OKR", "KPI", "周报", "复盘", "对齐", "排期", "里程碑",
            "待办事项", "会议纪要", "推进节奏", "优先级", "闭环",
        ],
    },
    {
        "id": "bilingual",
        "title": "中英混说",
        "keywords": ["Review", "Sync", "Deck"],
        "size": "md",
        "accent": "sky",
        "offset_y": -8,
        "float_dur": 6.1,
        "float_delay": -3.6,
        "persona": "双语达人",
        "hotwords": [
            "Review", "Sync", "Deck", "Roadmap", "Timeline", "Feedback",
            "Follow-up", "Workshop", "Brainstorm", "Demo", "Pitch",
        ],
    },
    {
        "id": "macro",
        "title": "宏观与出海",
        "keywords": ["通胀", "降息", "跨境出海"],
        "size": "sm",
        "accent": "amber",
        "offset_y": 14,
        "float_dur": 7.1,
        "float_delay": -1.1,
        "persona": "全球视野派",
        "hotwords": [
            "美联储", "降息", "CPI", "PMI", "汇率", "美债收益率",
            "关税", "出海", "东南亚", "跨境电商", "流动性",
        ],
    },
    {
        "id": "gaming_media",
        "title": "游戏与传媒",
        "keywords": ["流水", "版号", "短剧内容"],
        "size": "sm",
        "accent": "violet",
        "offset_y": -10,
        "float_dur": 6.3,
        "float_delay": -2.5,
        "persona": "内容创作者",
        "hotwords": [
            "流水", "二游", "买量", "版号", "DAU", "留存", "短剧",
            "播客", "小红书", "短视频", "IP衍生",
        ],
    },
    {
        "id": "dialect",
        "title": "口语与方言",
        "keywords": ["轻声耳语", "顺口表达", "地方口音"],
        "size": "sm",
        "accent": "emerald",
        "offset_y": 8,
        "float_dur": 6.8,
        "float_delay": -3.9,
        "persona": "自然表达派",
        "hotwords": [
            "轻声", "耳语", "口语化", "自然顺词", "日常聊天",
        ],
    },
]

TOPIC_BY_ID: dict[str, dict] = {t["id"]: t for t in TOPIC_BUBBLES}


def sanitize_custom_words(raw_words: list[str] | str | None) -> list[str]:
    """清洗用户手动输入的专属词（支持中英文逗号/顿号/换行分隔，最多保留 40 个去重词）。"""
    if raw_words is None:
        return []
    if isinstance(raw_words, str):
        parts = []
        cur = raw_words.replace("，", ",").replace("、", ",").replace("\n", ",").replace(";", ",")
        parts = cur.split(",")
    else:
        parts = [str(x) for x in raw_words]
    out: list[str] = []
    seen: set[str] = set()
    for p in parts:
        w = p.strip()
        if not w or len(w) > 24:
            continue
        k = w.lower()
        if k not in seen:
            seen.add(k)
            out.append(w)
        if len(out) >= 40:
            break
    return out


def build_persona_summary(selected_ids: list[str], custom_words: list[str] | None = None) -> dict:
    """根据用户点选的圆泡泡与专属词，生成真实生效的火山热词、润色提示和画像称号。"""
    valid_ids: list[str] = []
    for tid in selected_ids or []:
        t = str(tid).strip()
        if t in TOPIC_BY_ID and t not in valid_ids:
            valid_ids.append(t)

    cwords = sanitize_custom_words(custom_words)
    hotwords: list[str] = []
    seen: set[str] = set()
    # 专属词永远最优先进火山热词列表
    for w in cwords:
        k = w.lower()
        if k not in seen:
            seen.add(k)
            hotwords.append(w)
    for tid in valid_ids:
        for w in TOPIC_BY_ID[tid]["hotwords"]:
            k = w.lower()
            if k not in seen:
                seen.add(k)
                hotwords.append(w)

    titles = [TOPIC_BY_ID[tid]["title"] for tid in valid_ids]
    personas = [TOPIC_BY_ID[tid]["persona"] for tid in valid_ids]
    if not personas:
        persona_title = "全能自适应声音画像"
    elif len(personas) == 1:
        persona_title = personas[0]
    else:
        persona_title = " × ".join(personas[:2]) + (f" +{len(personas) - 2}" if len(personas) > 2 else "")

    prompt_parts: list[str] = []
    if titles:
        prompt_parts.append(f"用户常聊领域：{'、'.join(titles[:6])}")
    if cwords:
        prompt_parts.append(f"用户专属常用词（听到近似发音优先保留原拼写）：{'、'.join(cwords[:20])}")

    # 推荐对应的本地词库偏好模式
    if "ai_dev" in valid_ids and len(valid_ids) <= 2 and "finance" not in valid_ids:
        recommended_domain = "dev"
    elif "finance" in valid_ids and len(valid_ids) == 1:
        recommended_domain = "finance"
    elif "semiconductor" in valid_ids and len(valid_ids) == 1:
        recommended_domain = "tech"
    else:
        recommended_domain = "auto"

    return {
        "topics": valid_ids,
        "custom_words": cwords,
        "hotwords": hotwords,
        "unlocked_count": len(hotwords) + (len(valid_ids) * 28),
        "persona_title": persona_title,
        "prompt_hint": "；".join(prompt_parts),
        "recommended_domain": recommended_domain,
    }


def render_onboarding_html(initial_state: dict, csrf_token: str, app_version: str = "1.4.0") -> str:
    """渲染零外部依赖、青瓷水彩气泡 + 瑞士杂志极简版式「Brisa 微风」欢迎引导页（离线 100% 秒开）。"""
    safe_ver = html.escape(str(app_version))
    init_json = json.dumps(
        {
            "topics": list(initial_state.get("topics") or []),
            "custom_words": list(initial_state.get("custom_words") or []),
            "volc_app_id": str(initial_state.get("volc_app_id") or ""),
            "volc_access_token": str(initial_state.get("volc_access_token") or ""),
            "deepseek_api_key": str(initial_state.get("deepseek_api_key") or ""),
            "ptt_key": str(initial_state.get("ptt_key") or "opt_r"),
            "trigger_mode": str(initial_state.get("trigger_mode") or "hold"),
            "acc_ok": bool(initial_state.get("acc_ok", False)),
            "has_keys": bool(initial_state.get("volc_app_id") and initial_state.get("volc_access_token")),
            "csrf": csrf_token,
            "bubbles": TOPIC_BUBBLES,
        },
        ensure_ascii=False,
    ).replace("</", "<\\/")

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>Brisa 微风 · 定制你的专属声音画像</title>
<style>
  :root {{
    --paper: #F6F4EF;
    --card: rgba(252, 251, 248, 0.72);
    --rule: rgba(27, 33, 30, 0.11);
    --rule-strong: rgba(27, 33, 30, 0.22);
    --ink: #1B211E;
    --ink-soft: #48504B;
    --muted: #767D78;
    --celadon: #217A5E;
    --green: #1E7A58;
    --serif: "New York", "Baskerville", "Georgia", "Songti SC", "STSong", "Noto Serif SC", serif;
    --sans: -apple-system, BlinkMacSystemFont, "PingFang SC", "SF Pro Text", "Helvetica Neue", sans-serif;
  }}
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  html, body {{
    min-height: 100%;
    background: var(--paper);
    color: var(--ink);
    font-family: var(--sans);
    overflow-x: hidden;
    -webkit-font-smoothing: antialiased;
  }}

  /* 晨光斜照与柔和亚麻空气感 */
  .ambient {{
    position: fixed;
    inset: 0;
    pointer-events: none;
    z-index: 0;
    background:
      linear-gradient(128deg, rgba(255, 253, 248, 0.72) 0%, rgba(255, 253, 248, 0) 38%, rgba(212, 227, 219, 0.18) 66%, rgba(255, 252, 246, 0.45) 100%),
      radial-gradient(ellipse 64% 48% at 15% 14%, rgba(218, 232, 224, 0.34), transparent 65%),
      radial-gradient(ellipse 56% 46% at 86% 22%, rgba(218, 231, 242, 0.28), transparent 65%),
      radial-gradient(ellipse 54% 40% at 52% 92%, rgba(238, 226, 214, 0.24), transparent 70%);
  }}

  .wrap {{
    position: relative;
    z-index: 1;
    max-width: 980px;
    margin: 0 auto;
    padding: 0 28px 54px;
  }}

  /* 瑞士杂志极简刊头 */
  .topbar {{
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 18px;
    padding: 22px 0 18px;
    margin-bottom: 34px;
    border-bottom: 1px solid var(--rule);
    flex-wrap: wrap;
  }}
  .brand {{
    display: flex;
    align-items: center;
    gap: 14px;
  }}
  .wordmark {{
    font-family: var(--serif);
    font-style: italic;
    font-size: 26px;
    font-weight: 500;
    letter-spacing: -0.02em;
    color: var(--ink);
    line-height: 1;
  }}
  .brand-sep {{
    width: 1px;
    height: 18px;
    background: var(--rule-strong);
  }}
  .brand-title {{ font-size: 12px; font-weight: 500; letter-spacing: 0.08em; text-transform: uppercase; color: var(--muted); }}
  .brand-sub {{ font-size: 11.5px; color: var(--muted); margin-top: 2px; }}

  /* 克制细线步骤条 */
  .steps {{
    display: flex;
    align-items: center;
    gap: 4px;
    background: rgba(255, 254, 250, 0.56);
    border: 1px solid var(--rule);
    padding: 4px;
    border-radius: 999px;
  }}
  .step-pill {{
    display: flex;
    align-items: center;
    gap: 6px;
    padding: 6px 14px;
    border-radius: 999px;
    font-size: 12px;
    color: var(--muted);
    cursor: pointer;
    transition: all .22s ease;
    border: 1px solid transparent;
    background: transparent;
  }}
  .step-pill.active {{
    color: #FAF9F6;
    font-weight: 500;
    background: var(--ink);
  }}
  .step-pill.done:not(.active) {{
    color: var(--celadon);
    background: rgba(43, 104, 98, 0.09);
  }}

  /* 主面板 */
  .panel {{
    display: none;
    animation: fadeUp .32s cubic-bezier(.22, 1, .36, 1);
  }}
  .panel.active {{ display: block; }}
  @keyframes fadeUp {{
    from {{ opacity: 0; transform: translateY(10px); }}
    to {{ opacity: 1; transform: translateY(0); }}
  }}

  .hero {{
    text-align: center;
    margin-bottom: 24px;
  }}
  .hero h1 {{
    font-family: var(--serif);
    font-size: clamp(26px, 3.6vw, 34px);
    font-weight: 500;
    letter-spacing: -0.015em;
    color: var(--ink);
    margin-bottom: 10px;
  }}
  .hero p {{
    font-size: 14px;
    color: var(--ink-soft);
    line-height: 1.7;
    max-width: 580px;
    margin: 0 auto;
  }}

  /* 杂志风实时画像细线状态条 */
  .persona-bar {{
    display: flex;
    align-items: center;
    justify-content: space-between;
    flex-wrap: wrap;
    gap: 12px;
    border-top: 1px solid var(--rule);
    border-bottom: 1px solid var(--rule);
    padding: 13px 2px;
    margin-bottom: 18px;
  }}
  .persona-left {{
    display: flex;
    align-items: center;
    gap: 10px;
    font-size: 13px;
    color: var(--muted);
  }}
  .persona-badge {{
    padding: 3px 11px;
    border-radius: 999px;
    background: rgba(43, 104, 98, 0.10);
    color: var(--celadon);
    font-weight: 600;
    font-size: 12.5px;
  }}
  .persona-right {{
    display: flex;
    align-items: center;
    gap: 12px;
    font-size: 12.5px;
    color: var(--muted);
  }}
  .hot-num {{
    font-family: var(--serif);
    font-style: italic;
    color: var(--celadon);
    font-weight: 600;
    font-size: 17px;
    font-variant-numeric: tabular-nums;
  }}
  .mini-link {{
    background: transparent;
    border: 1px solid var(--rule-strong);
    color: var(--ink-soft);
    font-size: 12px;
    padding: 4px 12px;
    border-radius: 999px;
    cursor: pointer;
    transition: all .18s ease;
  }}
  .mini-link:hover {{
    border-color: var(--celadon);
    color: var(--celadon);
    background: rgba(255, 255, 255, 0.65);
  }}

  /* 开放式温柔水彩琉璃气泡舞台（去掉笨重白卡片框） */
  .bubble-stage {{
    display: flex;
    flex-wrap: wrap;
    justify-content: center;
    align-items: center;
    gap: 18px 22px;
    padding: 22px 8px 28px;
    min-height: 360px;
    margin-bottom: 16px;
    position: relative;
  }}

  .bubble {{
    position: relative;
    border-radius: 50%;
    border: 1px solid rgba(255, 255, 255, 0.88);
    background: radial-gradient(circle at 30% 24%, rgba(255, 255, 255, 0.90) 0%, rgba(215, 231, 221, 0.80) 58%, rgba(190, 213, 199, 0.72) 100%);
    color: var(--ink);
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    text-align: center;
    padding: 13px 10px;
    cursor: pointer;
    user-select: none;
    outline: none;
    box-shadow:
      0 14px 28px rgba(48, 60, 54, 0.075),
      inset 0 2px 7px rgba(255, 255, 255, 0.92),
      inset 0 -6px 14px rgba(120, 140, 130, 0.08);
    backdrop-filter: blur(8px);
    animation: bubbleFloat var(--dur, 6.8s) ease-in-out infinite;
    animation-delay: var(--delay, 0s);
    transition: transform .28s cubic-bezier(.34, 1.56, .64, 1), border-color .22s ease, box-shadow .28s ease, background .28s ease, color .2s ease;
    margin-top: var(--oy, 0px);
  }}
  .bubble::after {{
    content: "";
    position: absolute;
    top: 11%;
    left: 20%;
    width: 34%;
    height: 17%;
    border-radius: 50%;
    background: linear-gradient(180deg, rgba(255,255,255,0.72), rgba(255,255,255,0));
    transform: rotate(-22deg);
    pointer-events: none;
  }}
  .bubble.size-lg {{ width: 140px; height: 140px; }}
  .bubble.size-md {{ width: 126px; height: 126px; }}
  .bubble.size-sm {{ width: 114px; height: 114px; }}

  /* 四款低饱和植物/海盐水彩琉璃色 */
  .bubble.acc-emerald,
  .bubble.acc-gold {{
    background: radial-gradient(circle at 30% 24%, rgba(255,255,255,0.90) 0%, rgba(215,231,221,0.82) 58%, rgba(190,213,199,0.74) 100%);
  }}
  .bubble.acc-cyan,
  .bubble.acc-sky {{
    background: radial-gradient(circle at 30% 24%, rgba(255,255,255,0.90) 0%, rgba(214,228,240,0.82) 58%, rgba(189,209,227,0.74) 100%);
  }}
  .bubble.acc-amber,
  .bubble.acc-peach {{
    background: radial-gradient(circle at 30% 24%, rgba(255,255,255,0.92) 0%, rgba(238,229,212,0.84) 58%, rgba(223,210,187,0.76) 100%);
  }}
  .bubble.acc-rose,
  .bubble.acc-violet {{
    background: radial-gradient(circle at 30% 24%, rgba(255,255,255,0.90) 0%, rgba(239,224,218,0.82) 58%, rgba(224,202,194,0.74) 100%);
  }}

  @keyframes bubbleFloat {{
    0%, 100% {{ transform: translateY(0px) translateX(0px); }}
    50%      {{ transform: translateY(-7px) translateX(2px); }}
  }}

  .bubble:hover {{
    animation-play-state: paused;
    transform: translateY(-5px) scale(1.06);
    border-color: rgba(255, 255, 255, 0.98);
    box-shadow:
      0 20px 36px rgba(40, 56, 50, 0.11),
      inset 0 2px 8px rgba(255, 255, 255, 0.96);
  }}

  .bubble.selected {{
    background: radial-gradient(circle at 28% 22%, #379A7B 0%, #217A5E 62%, #185E48 100%);
    border-color: rgba(255, 255, 255, 0.36);
    color: #FAF9F6;
    box-shadow:
      0 18px 34px rgba(43, 104, 98, 0.24),
      inset 0 2px 6px rgba(255, 255, 255, 0.18);
  }}
  .bubble.selected::after {{
    opacity: 0.22;
  }}
  .bubble.pop {{
    animation: popSpring .42s cubic-bezier(.34, 1.56, .64, 1);
  }}
  @keyframes popSpring {{
    0%   {{ transform: scale(0.88); }}
    55%  {{ transform: scale(1.10); }}
    100% {{ transform: scale(1.0); }}
  }}
  .bubble .ripple {{
    position: absolute;
    inset: -4px;
    border-radius: 50%;
    border: 1.5px solid rgba(43, 104, 98, 0.55);
    pointer-events: none;
    animation: rippleOut .55s ease-out forwards;
  }}
  @keyframes rippleOut {{
    from {{ transform: scale(0.95); opacity: 0.85; }}
    to   {{ transform: scale(1.34); opacity: 0; }}
  }}

  .bubble-check {{
    position: absolute;
    top: 9px;
    right: 11px;
    width: 20px;
    height: 20px;
    border-radius: 50%;
    background: rgba(250, 249, 246, 0.95);
    color: var(--celadon);
    font-size: 11px;
    font-weight: 700;
    box-shadow: 0 3px 8px rgba(20, 48, 44, 0.18);
    display: flex;
    align-items: center;
    justify-content: center;
    opacity: 0;
    transform: scale(0.4);
    transition: all .22s cubic-bezier(.34, 1.56, .64, 1);
  }}
  .bubble.selected .bubble-check {{
    opacity: 1;
    transform: scale(1);
  }}

  .bubble-title {{
    font-size: 14px;
    font-weight: 600;
    line-height: 1.25;
    margin-bottom: 5px;
    letter-spacing: -0.01em;
  }}
  .bubble.size-sm .bubble-title {{ font-size: 13px; }}
  .bubble-kws {{
    display: flex;
    flex-wrap: wrap;
    justify-content: center;
    gap: 3px 4px;
    max-width: 94%;
  }}
  .bubble-kw {{
    font-size: 10px;
    padding: 1.5px 6px;
    border-radius: 999px;
    background: rgba(27, 33, 30, 0.06);
    color: var(--ink-soft);
    line-height: 1.35;
  }}
  .bubble.selected .bubble-kw {{
    background: rgba(255, 255, 255, 0.18);
    color: #FAF9F6;
    font-weight: 500;
  }}

  /* 专属词补充条（杂志细线风） */
  .custom-box {{
    border-top: 1px solid var(--rule);
    border-bottom: 1px solid var(--rule);
    padding: 16px 0;
    margin-bottom: 24px;
  }}
  .custom-row {{
    display: flex;
    gap: 10px;
    align-items: center;
  }}
  .input {{
    flex: 1;
    width: 100%;
    background: rgba(255, 254, 250, 0.80);
    border: 1px solid var(--rule-strong);
    border-radius: 999px;
    color: var(--ink);
    padding: 11px 18px;
    font-size: 13.5px;
    outline: none;
    transition: border-color .2s ease, background .2s ease;
  }}
  .card .input {{
    border-radius: 10px;
  }}
  .input:focus {{
    border-color: var(--celadon);
    background: #FFFFFF;
  }}
  .tags {{
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
    margin-top: 10px;
  }}
  .tag {{
    display: inline-flex;
    align-items: center;
    gap: 6px;
    padding: 4px 12px;
    border-radius: 999px;
    background: rgba(43, 104, 98, 0.10);
    border: 1px solid rgba(43, 104, 98, 0.22);
    color: var(--celadon);
    font-size: 12.5px;
    font-weight: 500;
  }}
  .tag button {{
    background: none;
    border: none;
    color: var(--celadon);
    cursor: pointer;
    font-size: 14px;
    line-height: 1;
  }}

  /* 表单与设置面板（克制纸面细线） */
  .card {{
    background: var(--card);
    border: 1px solid var(--rule);
    border-radius: 12px;
    padding: 28px;
    margin-bottom: 22px;
    backdrop-filter: blur(14px);
  }}
  .field {{ margin-bottom: 18px; }}
  .field label {{
    display: block;
    font-size: 13px;
    color: var(--ink);
    margin-bottom: 7px;
    font-weight: 600;
  }}
  .field small {{
    display: block;
    font-size: 12px;
    color: var(--muted);
    margin-top: 6px;
  }}

  .key-grid {{
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 12px;
    margin-top: 12px;
  }}
  .hotkey-card {{
    padding: 15px 18px;
    border-radius: 10px;
    border: 1px solid var(--rule-strong);
    background: rgba(255, 254, 250, 0.7);
    cursor: pointer;
    text-align: left;
    color: var(--ink);
    transition: all .2s ease;
  }}
  .hotkey-card:hover {{ border-color: var(--celadon); background: #FFFFFF; }}
  .hotkey-card.selected {{
    border-color: var(--celadon);
    background: rgba(43, 104, 98, 0.08);
  }}
  .hotkey-card .hk-name {{ font-size: 14px; font-weight: 600; color: var(--ink); }}
  .hotkey-card .hk-desc {{ font-size: 12px; color: var(--muted); margin-top: 4px; }}

  .acc-box {{
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 14px;
    flex-wrap: wrap;
    padding: 16px 18px;
    border-radius: 10px;
    background: rgba(255, 254, 250, 0.8);
    border: 1px solid var(--rule-strong);
    margin-bottom: 16px;
  }}
  .acc-box.ok {{
    border-color: rgba(30, 122, 88, 0.42);
    background: rgba(30, 122, 88, 0.07);
  }}

  /* 按钮体系（炭墨黑 + 细线白） */
  .actions {{
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    flex-wrap: wrap;
  }}
  .btn {{
    padding: 11px 22px;
    border-radius: 999px;
    font-size: 13.5px;
    font-weight: 500;
    cursor: pointer;
    border: 1px solid var(--rule-strong);
    background: rgba(255, 254, 250, 0.85);
    color: var(--ink);
    transition: all .2s ease;
  }}
  .btn:hover {{ border-color: var(--celadon); color: var(--celadon); background: #FFFFFF; }}
  .btn-primary {{
    background: var(--ink);
    color: #FAF9F6;
    border-color: var(--ink);
    box-shadow: 0 10px 24px rgba(27, 33, 30, 0.14);
  }}
  .btn-primary:hover {{
    background: var(--celadon);
    border-color: var(--celadon);
    color: #FAF9F6;
    transform: translateY(-1px);
  }}
  .status-msg {{
    font-size: 13px;
    margin-top: 10px;
    min-height: 20px;
    color: var(--celadon);
  }}
  .status-msg.ok {{ color: var(--green); }}
  .status-msg.err {{ color: #C23B47; }}

  .done-banner {{
    display: none;
    text-align: center;
    padding: 44px 24px;
  }}
  .done-banner.show {{ display: block; animation: fadeUp .35s ease; }}
  .done-banner h2 {{ font-family: var(--serif); font-size: 26px; font-weight: 500; color: var(--ink); margin: 16px 0 10px; }}
  .done-banner p {{ color: var(--ink-soft); font-size: 14px; line-height: 1.7; }}

  @media (max-width: 680px) {{
    .wrap {{ padding: 0 16px 36px; }}
    .bubble {{ padding: 12px 9px; }}
    .bubble.size-lg {{ width: 124px; height: 124px; }}
    .bubble.size-md {{ width: 114px; height: 114px; }}
    .bubble.size-sm {{ width: 104px; height: 104px; }}
    .bubble-title {{ font-size: 13px; }}
    .key-grid {{ grid-template-columns: 1fr; }}
  }}
</style>
</head>
<body>
<div class="ambient"></div>
<div class="wrap">
  <header class="topbar">
    <div class="brand">
      <span class="wordmark">Brisa</span>
      <span class="brand-sep" aria-hidden="true"></span>
      <div>
        <div class="brand-title">微风 · v{safe_ver}</div>
        <div class="brand-sub">话如微风，落字无声 · 画像与密钥 100% 留在本机</div>
      </div>
    </div>
    <nav class="steps" aria-label="设置步骤">
      <button class="step-pill active" id="pill-1" onclick="goStep(1)">01 选水彩泡泡</button>
      <button class="step-pill" id="pill-2" onclick="goStep(2)">02 绑定密钥</button>
      <button class="step-pill" id="pill-3" onclick="goStep(3)">03 权限与按键</button>
    </nav>
  </header>

  <!-- STEP 1: 温柔水彩圆泡泡云 -->
  <section class="panel active" id="step-1">
    <div class="hero">
      <h1>点亮你平时最常聊的话题泡泡</h1>
      <p>像挑歌单一样轻点几颗水彩泡泡，Brisa 第一句话就能听懂你的行业行话和专有名词；用得越多，还会越懂你。</p>
    </div>

    <div class="persona-bar">
      <div class="persona-left">
        <span>当前声音画像</span>
        <span class="persona-badge" id="persona-title">全能自适应声音画像</span>
      </div>
      <div class="persona-right">
        <span>已点亮 <strong id="sel-count" style="color:#1B211E">0</strong> 颗 · 解锁 <span class="hot-num" id="hot-count">0</span> 专属词</span>
        <button class="mini-link" type="button" onclick="randomPick()">随机推荐</button>
        <button class="mini-link" type="button" onclick="clearPick()">清空</button>
      </div>
    </div>

    <div class="bubble-stage" id="bubble-stage" role="group" aria-label="兴趣词库泡泡"></div>

    <div class="custom-box">
      <div class="custom-row">
        <input class="input" id="custom-input" type="text" placeholder="再添几个你最常说的专属词（如公司名、项目名、同事名，按回车添加）" />
        <button class="btn" type="button" onclick="addCustomWord()">添加</button>
      </div>
      <div class="tags" id="custom-tags"></div>
    </div>

    <div class="actions">
      <button class="btn" type="button" onclick="saveOnlyFromStep1()" id="btn-quick-save" style="display:none">仅保存画像并完成</button>
      <div style="flex:1"></div>
      <button class="btn btn-primary" type="button" onclick="goStep(2)">下一步 · 绑定直连钥匙 →</button>
    </div>
  </section>

  <!-- STEP 2: 直连钥匙 -->
  <section class="panel" id="step-2">
    <div class="hero">
      <h1>填上你自己的语音直连钥匙</h1>
      <p>语音直接从你的电脑发给你的火山账号，绝不经过任何第三方中转；DeepSeek 选填，不填也有 0ms 本地词库。</p>
    </div>
    <div class="card">
      <div class="field">
        <label for="inp-app-id">火山引擎 APP ID（必填）</label>
        <input class="input" id="inp-app-id" type="text" placeholder="例：1234567890" autocomplete="off" />
      </div>
      <div class="field">
        <label for="inp-token">火山引擎 Access Token（必填）</label>
        <input class="input" id="inp-token" type="password" placeholder="在火山引擎语音控制台复制 Access Token" autocomplete="off" />
      </div>
      <div class="field">
        <label for="inp-ds">DeepSeek API Key（可选，留空即 0ms 本地极速模式）</label>
        <input class="input" id="inp-ds" type="password" placeholder="sk-...（选填，用于长句智能顺词与润色）" autocomplete="off" />
        <small>全部密钥仅保存在本机 <code>~/.avi_standalone_config.json</code>（仅当前用户可读）。</small>
      </div>
      <div style="display:flex;align-items:center;gap:12px;flex-wrap:wrap;">
        <button class="btn" type="button" onclick="testKeys()">一键测速验证</button>
        <span class="status-msg" id="key-status" style="margin:0;"></span>
      </div>
    </div>
    <div class="actions">
      <button class="btn" type="button" onclick="goStep(1)">← 返回挑泡泡</button>
      <button class="btn btn-primary" type="button" onclick="saveAndNextStep3()">保存并进入最后一步 →</button>
    </div>
  </section>

  <!-- STEP 3: 快捷键与权限 -->
  <section class="panel" id="step-3">
    <div class="hero">
      <h1>选个顺手的按键，马上开麦</h1>
      <p>按住说话、松手秒出字，左手常用的左 Command 快捷键完全不受影响。</p>
    </div>
    <div class="card">
      <div class="acc-box" id="acc-box">
        <div>
          <div style="font-size:15px;font-weight:600;" id="acc-title">自动敲字权限（辅助功能）</div>
          <div style="font-size:12.5px;color:var(--muted);margin-top:4px;" id="acc-desc">点右侧按钮后在系统设置里把【Brisa】开关打开，本页会自动同步绿灯。</div>
        </div>
        <div style="display:flex;gap:8px;flex-wrap:wrap;">
          <button class="btn btn-primary" type="button" onclick="grantAcc()">去系统设置授权</button>
          <button class="btn" type="button" onclick="revealApp()">定位 Brisa.app</button>
        </div>
      </div>

      <div style="font-size:13.5px;font-weight:600;margin-top:18px;">触发方式（随时可在菜单栏切换）：</div>
      <div class="key-grid" id="trigger-grid">
        <button class="hotkey-card" data-mode="hold" onclick="pickTriggerMode('hold')">
          <div class="hk-name">按住说话 · 松手出字</div>
          <div class="hk-desc">短句最干脆；连按两下也可自动锁定持续录音</div>
        </button>
        <button class="hotkey-card" data-mode="toggle" onclick="pickTriggerMode('toggle')">
          <div class="hk-name">单击开始 · 再按结束（免长按）</div>
          <div class="hk-desc">按一下右 Option 即可持续说话，再按一下结束落字</div>
        </button>
      </div>

      <div style="font-size:13.5px;font-weight:600;margin-top:20px;">语音快捷键（随时可在菜单栏切换）：</div>
      <div class="key-grid" id="hotkey-grid">
        <button class="hotkey-card" data-key="opt_r" onclick="pickKey('opt_r')">
          <div class="hk-name">右 Option ⌥（推荐）</div>
          <div class="hk-desc">最不容易和任何软件快捷键冲突</div>
        </button>
        <button class="hotkey-card" data-key="cmd_r" onclick="pickKey('cmd_r')">
          <div class="hk-name">右 Command ⌘</div>
          <div class="hk-desc">空格键紧挨着，大拇指最顺手</div>
        </button>
        <button class="hotkey-card" data-key="ctrl_r" onclick="pickKey('ctrl_r')">
          <div class="hk-name">右 Control ⌃</div>
          <div class="hk-desc">外接机械键盘常用</div>
        </button>
        <button class="hotkey-card" data-key="fn" onclick="pickKey('fn')">
          <div class="hk-name">Fn 键</div>
          <div class="hk-desc">Mac 笔记本左下角独立键</div>
        </button>
      </div>
      <div class="status-msg" id="final-status"></div>
    </div>
    <div class="actions">
      <button class="btn" type="button" onclick="goStep(2)">← 返回改钥匙</button>
      <button class="btn btn-primary" type="button" onclick="finishAll()">完成设置，开始说话</button>
    </div>
  </section>

  <!-- 完成态 -->
  <section class="card done-banner" id="done-banner">
    <div style="font-family:var(--serif);font-style:italic;font-size:36px;color:var(--celadon);">Brisa</div>
    <h2>你的专属 Brisa 微风已就绪</h2>
    <p id="done-summary">专属词库画像与热词已立即生效。现在可以关掉此页面，在任意输入框按住快捷键轻声说第一句话试试。</p>
  </section>
</div>

<script>
const INIT = {init_json};
const state = {{
  step: 1,
  topics: new Set(INIT.topics || []),
  customWords: [...(INIT.custom_words || [])],
  pttKey: INIT.ptt_key || "opt_r",
  triggerMode: INIT.trigger_mode || "hold",
  accOk: !!INIT.acc_ok,
}};

function renderBubbles() {{
  const stage = document.getElementById("bubble-stage");
  stage.innerHTML = "";
  INIT.bubbles.forEach((b) => {{
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = `bubble size-${{b.size}} acc-${{b.accent}}` + (state.topics.has(b.id) ? " selected" : "");
    btn.style.setProperty("--oy", `${{b.offset_y}}px`);
    btn.style.setProperty("--dur", `${{b.float_dur}}s`);
    btn.style.setProperty("--delay", `${{b.float_delay}}s`);
    btn.setAttribute("data-id", b.id);
    btn.setAttribute("aria-pressed", state.topics.has(b.id) ? "true" : "false");
    const kws = b.keywords.map((k) => `<span class="bubble-kw">${{k}}</span>`).join("");
    btn.innerHTML = `<span class="bubble-check">✓</span><div class="bubble-title">${{b.title}}</div><div class="bubble-kws">${{kws}}</div>`;
    btn.onclick = () => toggleBubble(b.id, btn);
    stage.appendChild(btn);
  }});
  updatePersona();
}}

function toggleBubble(id, el) {{
  if (state.topics.has(id)) {{
    state.topics.delete(id);
    el.classList.remove("selected");
    el.setAttribute("aria-pressed", "false");
  }} else {{
    state.topics.add(id);
    el.classList.add("selected");
    el.setAttribute("aria-pressed", "true");
    el.classList.remove("pop");
    void el.offsetWidth;
    el.classList.add("pop");
    const rip = document.createElement("span");
    rip.className = "ripple";
    el.appendChild(rip);
    setTimeout(() => rip.remove(), 560);
  }}
  updatePersona();
}}

function updatePersona() {{
  const picked = INIT.bubbles.filter((b) => state.topics.has(b.id));
  const personas = picked.map((b) => b.persona);
  let title = "全能自适应声音画像";
  if (personas.length === 1) title = personas[0];
  else if (personas.length >= 2) title = personas.slice(0, 2).join(" × ") + (personas.length > 2 ? ` +${{personas.length - 2}}` : "");

  const hwSet = new Set(state.customWords.map((w) => w.toLowerCase()));
  picked.forEach((b) => b.hotwords.forEach((w) => hwSet.add(w.toLowerCase())));
  const unlocked = hwSet.size + picked.length * 28;

  document.getElementById("persona-title").textContent = title;
  document.getElementById("sel-count").textContent = String(picked.length);
  document.getElementById("hot-count").textContent = String(unlocked);
}}

function randomPick() {{
  state.topics.clear();
  ["ai_dev", "finance", "office", "bilingual"].forEach((id) => state.topics.add(id));
  renderBubbles();
}}

function clearPick() {{
  state.topics.clear();
  renderBubbles();
}}

function renderCustomTags() {{
  const box = document.getElementById("custom-tags");
  box.innerHTML = "";
  state.customWords.forEach((w, i) => {{
    const el = document.createElement("span");
    el.className = "tag";
    el.appendChild(document.createTextNode(w + " "));
    const btn = document.createElement("button");
    btn.type = "button";
    btn.setAttribute("aria-label", "删除");
    btn.textContent = "×";
    btn.onclick = () => removeWord(i);
    el.appendChild(btn);
    box.appendChild(el);
  }});
  updatePersona();
}}

function addCustomWord() {{
  const inp = document.getElementById("custom-input");
  const raw = (inp.value || "").replace(/[，、;；\\n]/g, ",");
  raw.split(",").forEach((part) => {{
    const w = part.trim();
    if (w && w.length <= 24 && !state.customWords.some((x) => x.toLowerCase() === w.toLowerCase()) && state.customWords.length < 40) {{
      state.customWords.push(w);
    }}
  }});
  inp.value = "";
  renderCustomTags();
}}

function removeWord(idx) {{
  state.customWords.splice(idx, 1);
  renderCustomTags();
}}

document.getElementById("custom-input").addEventListener("keydown", (e) => {{
  if (e.key === "Enter") {{ e.preventDefault(); addCustomWord(); }}
}});

function goStep(n) {{
  state.step = n;
  [1, 2, 3].forEach((i) => {{
    document.getElementById(`step-${{i}}`).classList.toggle("active", i === n);
    const pill = document.getElementById(`pill-${{i}}`);
    pill.classList.toggle("active", i === n);
    pill.classList.toggle("done", i < n);
  }});
  document.getElementById("done-banner").classList.remove("show");
}}

function pickKey(k) {{
  state.pttKey = k;
  document.querySelectorAll("#hotkey-grid .hotkey-card").forEach((c) => {{
    c.classList.toggle("selected", c.getAttribute("data-key") === k);
  }});
}}

function pickTriggerMode(m) {{
  state.triggerMode = m === "toggle" ? "toggle" : "hold";
  document.querySelectorAll("#trigger-grid .hotkey-card").forEach((c) => {{
    c.classList.toggle("selected", c.getAttribute("data-mode") === state.triggerMode);
  }});
}}

function renderAcc(ok) {{
  state.accOk = !!ok;
  const box = document.getElementById("acc-box");
  box.classList.toggle("ok", state.accOk);
  document.getElementById("acc-title").textContent = state.accOk
    ? "✓ 自动敲字权限已就绪"
    : "自动敲字权限（辅助功能）";
  document.getElementById("acc-desc").textContent = state.accOk
    ? "权限已打通，现在随时可以用快捷键直接把语音敲进任意软件。"
    : "点右侧按钮后在系统设置里把【Brisa】开关打开，本页会自动同步绿灯。";
}}

async function apiPost(path, body) {{
  const r = await fetch(path, {{
    method: "POST",
    headers: {{ "Content-Type": "application/json", "X-AVI-CSRF": INIT.csrf }},
    body: JSON.stringify(body || {{}}),
  }});
  return r.json();
}}

async function testKeys() {{
  const st = document.getElementById("key-status");
  st.className = "status-msg";
  st.textContent = "正在测试火山直连…";
  try {{
    const res = await apiPost("/api/test_keys", {{
      volc_app_id: document.getElementById("inp-app-id").value.trim(),
      volc_access_token: document.getElementById("inp-token").value.trim(),
    }});
    st.className = "status-msg " + (res.ok ? "ok" : "err");
    st.textContent = (res.ok ? "✓ " : "× ") + (res.message || "");
  }} catch (e) {{
    st.className = "status-msg err";
    st.textContent = "× 测速请求失败";
  }}
}}

function collectPayload() {{
  return {{
    topics: Array.from(state.topics),
    custom_words: state.customWords,
    volc_app_id: document.getElementById("inp-app-id").value.trim(),
    volc_access_token: document.getElementById("inp-token").value.trim(),
    deepseek_api_key: document.getElementById("inp-ds").value.trim(),
    ptt_key: state.pttKey,
    trigger_mode: state.triggerMode,
    onboarding_done: true,
  }};
}}

async function saveOnlyFromStep1() {{
  const res = await apiPost("/api/save", collectPayload());
  showDone(res.persona_title, res.unlocked_count);
}}

async function saveAndNextStep3() {{
  await apiPost("/api/save", collectPayload());
  goStep(3);
}}

async function grantAcc() {{
  await apiPost("/api/grant_acc", {{}});
}}

async function revealApp() {{
  await apiPost("/api/reveal_app", {{}});
}}

async function finishAll() {{
  const res = await apiPost("/api/done", collectPayload());
  showDone(res.persona_title, res.unlocked_count);
}}

function showDone(persona, count) {{
  [1, 2, 3].forEach((i) => document.getElementById(`step-${{i}}`).classList.remove("active"));
  const b = document.getElementById("done-banner");
  b.classList.add("show");
  document.getElementById("done-summary").textContent =
    `画像「${{persona || "全能自适应声音画像"}}」已生效，解锁 ${{count || 0}} 个专属热词。现在可以关闭此页面，在任意输入框按住快捷键说第一句话试试！`;
}}

// 初始化默认值
document.getElementById("inp-app-id").value = INIT.volc_app_id || "";
document.getElementById("inp-token").value = INIT.volc_access_token || "";
document.getElementById("inp-ds").value = INIT.deepseek_api_key || "";
if (INIT.has_keys) {{
  document.getElementById("btn-quick-save").style.display = "inline-block";
}}
pickKey(state.pttKey);
pickTriggerMode(state.triggerMode);
renderAcc(state.accOk);
renderBubbles();
renderCustomTags();

// 原生弹窗内拦截外链，用默认浏览器打开；完成时自动关闭弹窗
document.addEventListener("click", (ev) => {{
  const a = ev.target && ev.target.closest ? ev.target.closest("a[href]") : null;
  if (!a) return;
  const href = a.getAttribute("href") || "";
  if ((href.startsWith("https://") || href.startsWith("http://")) && window.webkit && window.webkit.messageHandlers && window.webkit.messageHandlers.brisaHost) {{
    ev.preventDefault();
    window.webkit.messageHandlers.brisaHost.postMessage("open:" + href);
  }}
}});

// 每 1.5s 轮询辅助功能权限，勾完自动变绿灯
setInterval(async () => {{
  if (state.step !== 3 || state.accOk) return;
  try {{
    const r = await fetch(`/api/acc_status?t=${{encodeURIComponent(INIT.csrf)}}`);
    if (r.ok) {{
      const d = await r.json();
      if (d.acc_ok) renderAcc(true);
    }}
  }} catch (_e) {{}}
}}, 1500);
</script>
</body>
</html>"""


class StandaloneOnboardingServer:
    """仅绑定 127.0.0.1 随机端口的临时本地引导服务，带会话 CSRF 令牌，完成后自动关闭。"""

    def __init__(
        self,
        *,
        get_state: Callable[[], dict],
        on_save: Callable[[dict], dict],
        on_test_keys: Callable[[str, str], tuple[bool, str]],
        on_grant_acc: Callable[[], None],
        on_reveal_app: Callable[[], None],
        check_acc: Callable[[], bool],
        app_version: str = "1.2.0",
    ) -> None:
        self._get_state = get_state
        self._on_save = on_save
        self._on_test_keys = on_test_keys
        self._on_grant_acc = on_grant_acc
        self._on_reveal_app = on_reveal_app
        self._check_acc = check_acc
        self._app_version = app_version
        self._csrf = secrets.token_urlsafe(16)
        self._httpd: ThreadingHTTPServer | None = None
        self._port = 0
        self._lock = threading.Lock()

    def start(self) -> str:
        with self._lock:
            if self._httpd is not None and self._port > 0:
                return f"http://127.0.0.1:{self._port}/?t={urllib.parse.quote(self._csrf)}"

            owner = self

            class _Handler(BaseHTTPRequestHandler):
                def log_message(self, format: str, *args) -> None:  # noqa: A002
                    return

                def _send_json(self, obj: dict, code: int = 200) -> None:
                    raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
                    self.send_response(code)
                    self.send_header("Content-Type", "application/json; charset=utf-8")
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("Content-Length", str(len(raw)))
                    self.end_headers()
                    self.wfile.write(raw)

                def _csrf_ok(self) -> bool:
                    parsed = urllib.parse.urlparse(self.path)
                    qs = urllib.parse.parse_qs(parsed.query)
                    tok = self.headers.get("X-AVI-CSRF") or (qs.get("t") or [""])[0]
                    return bool(tok) and secrets.compare_digest(tok, owner._csrf)

                def do_GET(self) -> None:  # noqa: N802
                    parsed = urllib.parse.urlparse(self.path)
                    if not self._csrf_ok():
                        self._send_json({"error": "forbidden"}, code=403)
                        return
                    if parsed.path in ("/", "/index.html"):
                        st = dict(owner._get_state())
                        st["acc_ok"] = bool(owner._check_acc())
                        body = render_onboarding_html(st, owner._csrf, app_version=owner._app_version).encode("utf-8")
                        self.send_response(200)
                        self.send_header("Content-Type", "text/html; charset=utf-8")
                        self.send_header("Cache-Control", "no-store")
                        self.send_header("Content-Length", str(len(body)))
                        self.end_headers()
                        self.wfile.write(body)
                        return
                    if parsed.path == "/settings":
                        st = dict(owner._get_state())
                        st["acc_ok"] = bool(owner._check_acc())
                        body = render_settings_html(
                            st,
                            csrf_token=owner._csrf,
                            api_base="",
                            app_version=owner._app_version,
                        ).encode("utf-8")
                        self.send_response(200)
                        self.send_header("Content-Type", "text/html; charset=utf-8")
                        self.send_header("Cache-Control", "no-store")
                        self.send_header("Content-Length", str(len(body)))
                        self.end_headers()
                        self.wfile.write(body)
                        return
                    if parsed.path == "/api/acc_status":
                        self._send_json({"acc_ok": bool(owner._check_acc())})
                        return
                    self._send_json({"error": "not found"}, code=404)

                def do_POST(self) -> None:  # noqa: N802
                    if not self._csrf_ok():
                        self._send_json({"error": "forbidden"}, code=403)
                        return
                    parsed = urllib.parse.urlparse(self.path)
                    length = min(65536, int(self.headers.get("Content-Length") or "0"))
                    raw = self.rfile.read(length) if length > 0 else b"{}"
                    try:
                        payload = json.loads(raw.decode("utf-8")) if raw else {}
                    except Exception:
                        payload = {}
                    if parsed.path == "/api/test_keys":
                        ok, msg = owner._on_test_keys(
                            str(payload.get("volc_app_id") or "").strip(),
                            str(payload.get("volc_access_token") or "").strip(),
                        )
                        self._send_json({"ok": bool(ok), "message": str(msg)})
                        return
                    if parsed.path == "/api/grant_acc":
                        owner._on_grant_acc()
                        self._send_json({"ok": True})
                        return
                    if parsed.path == "/api/reveal_app":
                        owner._on_reveal_app()
                        self._send_json({"ok": True})
                        return
                    if parsed.path in ("/api/save", "/api/prefs", "/api/learned/action", "/api/done"):
                        if parsed.path == "/api/learned/action":
                            payload = dict(payload) if isinstance(payload, dict) else {}
                            payload["_learned_action"] = True
                        res = owner._on_save(payload if isinstance(payload, dict) else {})
                        self._send_json({"ok": True, **(res or {})})
                        if parsed.path == "/api/done":
                            threading.Timer(1.5, owner.stop).start()
                        return
                    self._send_json({"error": "not found"}, code=404)

            httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
            httpd.daemon_threads = True
            self._httpd = httpd
            self._port = int(httpd.server_address[1])
            threading.Thread(target=httpd.serve_forever, daemon=True).start()
            return f"http://127.0.0.1:{self._port}/?t={urllib.parse.quote(self._csrf)}"

    def start_settings(self) -> str:
        """启动本地服务并返回独立的「偏好设置」页面链接。"""
        base = self.start()
        return base.replace("/?t=", "/settings?t=")

    def stop(self) -> None:
        with self._lock:
            httpd = self._httpd
            self._httpd = None
            self._port = 0
        if httpd is not None:
            with contextlib.suppress(Exception):
                httpd.shutdown()
                httpd.server_close()


def render_settings_html(
    state: dict,
    csrf_token: str = "",
    *,
    api_base: str = "",
    app_version: str = "1.5.7",
) -> str:
    """渲染 Brisa 精简清爽版原生桌面「偏好设置」弹窗（苹果系统设置 × 豆包输入法留白风）。"""
    hold_key = str(state.get("hold_key") or state.get("ptt_key") or "cmd_r")
    toggle_key = str(state.get("toggle_key") if "toggle_key" in state else "opt_r")
    accuracy_mode = str(state.get("accuracy_mode") or "smart")
    polish_mode = str(state.get("polish_mode") or "smart")
    punctuation_mode = str(state.get("punctuation_mode") or "all")
    spacing_mode = str(state.get("spacing_mode") or "keep")
    undo_restore_raw = bool(state.get("undo_restore_raw", True))
    auto_learn_edits = bool(state.get("auto_learn_edits", True))
    mic_policy = str(state.get("mic_policy") or "auto")
    active_mic_name = str(state.get("active_mic_name") or "系统默认麦克风")
    mic_devices = [str(x) for x in (state.get("mic_devices") or []) if str(x).strip()]
    selected_topics = list(state.get("selected_topics") or [])
    custom_words = list(state.get("custom_words") or [])
    learned_items = list(state.get("learned_items") or [])
    learned_candidates = list(state.get("learned_candidates") or [])
    recent_utterances = [str(x).strip() for x in (state.get("recent_utterances") or []) if str(x).strip()][:4]
    last_raw = str(state.get("last_raw_text") or "")
    last_final = str(state.get("last_final_text") or "")

    key_opts = [
        ("cmd_r", "右 ⌘"),
        ("opt_r", "右 ⌥"),
        ("shift_r", "右 ⇧"),
        ("fn", "Fn"),
        ("off", "已关闭"),
    ]
    key_menu_opts = [
        ("cmd_r", "右 Command ⌘"),
        ("opt_r", "右 Option ⌥"),
        ("shift_r", "右 Shift ⇧"),
        ("fn", "左下角 Fn"),
        ("off", "关闭"),
    ]

    def _opts_html(items: list[tuple[str, str]], cur: str) -> str:
        out = []
        for val, lbl in items:
            sel = " selected" if val == cur else ""
            out.append(f'<option value="{html.escape(val)}"{sel}>{html.escape(lbl)}</option>')
        return "".join(out)

    short_mic = active_mic_name.replace("MacBook ", "").replace("麦克风", "麦")
    mic_items: list[tuple[str, str]] = [
        ("auto", f"自动检测 ({short_mic})"),
        ("builtin", "始终机身麦"),
        ("system", "跟随系统默认"),
    ]
    seen_devs: set[str] = set()
    for dev in mic_devices:
        if dev not in seen_devs:
            seen_devs.add(dev)
            mic_items.append((f"device:{dev}", dev))
    if mic_policy.startswith("device:") and mic_policy not in {k for k, _ in mic_items}:
        mic_items.append((mic_policy, mic_policy[len("device:") :]))

    accuracy_items = [
        ("smart", "智能分流（短句秒出 · 免按长说精听）"),
        ("fast", "全程极速（最低延迟）"),
        ("high", "全程二遍精听（最高准度）"),
    ]
    polish_items = [
        ("smart", "智能极速"),
        ("fast", "纯极速（0 等待）"),
        ("always", "逐句深度润色"),
    ]
    punct_items = [
        ("all", "保留所有标点"),
        ("no_trailing", "去掉句末标点"),
        ("none", "无标点"),
    ]
    spacing_items = [
        ("auto", "前后自动加空格"),
        ("none", "前后无空格"),
        ("keep", "智能默认"),
    ]

    topic_cards = []
    for b in TOPIC_BUBBLES:
        bid = html.escape(str(b["id"]))
        title = html.escape(str(b["title"]))
        kws = " · ".join(html.escape(str(k)) for k in b.get("keywords", [])[:3])
        active_cls = " active" if b["id"] in selected_topics else ""
        topic_cards.append(
            f'<button type="button" class="topic-pill{active_cls}" data-id="{bid}">'
            f'<span class="tp-title">{title}</span><span class="tp-kws">{kws}</span></button>'
        )
    topics_html = "\n".join(topic_cards)

    words_json = json.dumps(custom_words, ensure_ascii=False)
    selected_json = json.dumps(selected_topics, ensure_ascii=False)
    learned_json = json.dumps(learned_items, ensure_ascii=False)
    cands_json = json.dumps(learned_candidates, ensure_ascii=False)
    key_short_map_json = json.dumps(dict(key_opts), ensure_ascii=False)
    api_url = html.escape(f"{api_base}/api/prefs")
    learn_api_url = html.escape(f"{api_base}/api/learned/action")
    csrf_js = json.dumps(csrf_token)

    recent_chips_html = "".join(
        f'<button type="button" class="chip recent-fill-chip" data-text="{html.escape(u)}" title="点击填入左侧错词框后删留听错的字">{html.escape(u[:24] + ("…" if len(u) > 24 else ""))}</button>'
        for u in recent_utterances
    )
    recent_pick_block = (
        f'<div class="recent-pick-row"><span class="learn-meta" style="margin-right:4px;">最近刚说：</span>{recent_chips_html}</div>'
        if recent_chips_html
        else ""
    )

    undo_block = (
        f'<div class="pair-box"><div class="pair-label">识别原文</div><div class="pair-val" id="last-raw">{html.escape(last_raw)}</div>'
        f'<div class="pair-label" style="margin-top:12px;">润色上屏</div><div class="pair-val">{html.escape(last_final or last_raw)}</div>'
        f'<button type="button" class="btn-soft" id="copy-raw-btn" style="margin-top:12px;">复制识别原文</button></div>'
        if last_raw
        else '<div class="empty-note">暂无最近语音记录，按快捷键说一句后即可在这里查看并一键复制识别原文。</div>'
    )
    learn_badge_count = len(learned_items) + len(learned_candidates)
    learn_badge_html = (
        f'<span class="nav-badge" id="learn-badge">{learn_badge_count}</span>'
        if learn_badge_count > 0
        else '<span class="nav-badge" id="learn-badge" style="display:none;">0</span>'
    )

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>Brisa 微风 · 偏好设置</title>
<style>
  :root {{
    --bg: #F6F6F4;
    --sidebar: #EFEFED;
    --card: #FFFFFF;
    --ink: #1C2320;
    --muted: #76817C;
    --celadon: #217A5E;
    --celadon-soft: rgba(33, 122, 94, 0.10);
    --rule: #E5E8E6;
    --pill: #F3F4F3;
  }}
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  html, body {{
    height: 100%;
    overflow: hidden;
  }}
  body {{
    font-family: -apple-system, BlinkMacSystemFont, "PingFang SC", "Helvetica Neue", sans-serif;
    background: var(--bg);
    color: var(--ink);
    display: flex;
    -webkit-font-smoothing: antialiased;
    -webkit-user-select: none;
    user-select: none;
  }}
  input, textarea, .pair-val {{
    -webkit-user-select: text;
    user-select: text;
  }}
  .sidebar {{
    width: 188px;
    height: 100vh;
    flex-shrink: 0;
    background: var(--sidebar);
    border-right: 1px solid var(--rule);
    padding: 18px 12px 14px;
    display: flex;
    flex-direction: column;
    gap: 4px;
  }}
  .sidebar-spacer {{ flex: 1; }}
  .brand {{
    display: flex;
    align-items: center;
    gap: 10px;
    padding: 2px 8px 16px;
  }}
  .brand-orb {{
    width: 28px;
    height: 28px;
    border-radius: 7px;
    background: linear-gradient(145deg, #A9DBC7 0%, #5CAD93 58%, #217A5E 100%);
    display: flex;
    align-items: center;
    justify-content: center;
    box-shadow: 0 2px 6px rgba(33, 122, 94, 0.18);
  }}
  .brand-name {{ font-size: 14px; font-weight: 600; color: var(--ink); }}
  .brand-ver {{ font-size: 11px; color: var(--muted); }}
  .nav-btn {{
    width: 100%;
    display: flex;
    align-items: center;
    gap: 9px;
    padding: 8px 11px;
    border-radius: 9px;
    border: none;
    background: transparent;
    color: #36403C;
    font-size: 13.5px;
    cursor: pointer;
    text-align: left;
    transition: background .15s ease, color .15s ease;
  }}
  .nav-btn:hover {{ background: rgba(0, 0, 0, 0.04); }}
  .nav-btn.active {{
    background: #FFFFFF;
    color: var(--celadon);
    font-weight: 600;
    box-shadow: 0 1px 4px rgba(0, 0, 0, 0.05);
  }}
  .nav-btn svg {{ width: 16px; height: 16px; stroke: currentColor; fill: none; stroke-width: 1.7; stroke-linecap: round; stroke-linejoin: round; flex-shrink: 0; }}
  .nav-badge {{
    margin-left: auto;
    font-size: 11px;
    font-weight: 600;
    padding: 1px 6px;
    border-radius: 999px;
    background: var(--celadon-soft);
    color: var(--celadon);
  }}
  .close-native-btn {{
    display: none;
    width: 100%;
    padding: 7px 12px;
    border-radius: 8px;
    border: 1px solid #D9DFDC;
    background: #FFFFFF;
    color: var(--ink);
    font-size: 13px;
    font-weight: 500;
    cursor: pointer;
  }}
  .close-native-btn:hover {{ border-color: var(--celadon); color: var(--celadon); }}
  .main {{
    flex: 1;
    height: 100vh;
    overflow-y: auto;
    padding: 20px 26px 26px;
  }}
  .page-title {{
    font-size: 18px;
    font-weight: 600;
    margin-bottom: 14px;
    color: var(--ink);
  }}
  .panel {{ display: none; }}
  .panel.active {{ display: block; }}
  .card {{
    background: var(--card);
    border: 1px solid var(--rule);
    border-radius: 12px;
    padding: 2px 16px;
    margin-bottom: 12px;
  }}
  .card-head {{
    font-size: 11.5px;
    font-weight: 600;
    color: var(--muted);
    padding: 11px 0 3px;
  }}
  .row {{
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 14px;
    padding: 11px 0;
    border-top: 1px solid #EEF1EF;
  }}
  .row:first-child, .card-head + .row {{ border-top: none; }}
  .row-info {{ flex: 1; min-width: 0; }}
  .row-title {{ font-size: 13.5px; font-weight: 500; color: var(--ink); }}
  .row-sub {{ font-size: 12px; color: var(--muted); margin-top: 2px; line-height: 1.35; }}

  /* 苹果原生风格按键胶囊 */
  .keycap-wrap {{
    position: relative;
    display: inline-flex;
    align-items: center;
    background: var(--pill);
    border: 1px solid #DDE2DF;
    border-radius: 8px;
    height: 30px;
    padding: 0 6px 0 11px;
    gap: 8px;
    transition: border-color .15s ease;
  }}
  .keycap-wrap:hover {{ border-color: rgba(33, 122, 94, 0.45); }}
  .keycap-select {{
    appearance: none;
    -webkit-appearance: none;
    border: none;
    background: transparent;
    font-size: 13px;
    font-weight: 500;
    color: var(--ink);
    cursor: pointer;
    outline: none;
    min-width: 62px;
    padding-right: 4px;
  }}
  .keycap-clear {{
    width: 16px;
    height: 16px;
    border-radius: 50%;
    border: none;
    background: #C4CCC8;
    color: #FFFFFF;
    font-size: 11px;
    line-height: 16px;
    text-align: center;
    cursor: pointer;
    flex-shrink: 0;
  }}
  .keycap-clear:hover {{ background: #96A39D; }}

  /* 轻盈胶囊下拉 */
  select.pill-select {{
    appearance: none;
    -webkit-appearance: none;
    background: var(--pill) url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='11' height='11' viewBox='0 0 24 24' fill='none' stroke='%236c7772' stroke-width='2.2' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpolyline points='6 9 12 15 18 9'/%3E%3C/svg%3E") no-repeat right 10px center;
    border: 1px solid #DDE2DF;
    border-radius: 8px;
    height: 30px;
    padding: 0 28px 0 11px;
    font-size: 12.5px;
    color: var(--ink);
    min-width: 146px;
    max-width: 220px;
    cursor: pointer;
    outline: none;
  }}
  select.pill-select:focus {{ border-color: var(--celadon); }}

  /* 开关 */
  .switch {{ position: relative; width: 40px; height: 22px; flex-shrink: 0; }}
  .switch input {{ opacity: 0; width: 0; height: 0; }}
  .slider {{
    position: absolute; inset: 0; background: #D2D7D5; border-radius: 999px;
    cursor: pointer; transition: background .18s ease;
  }}
  .slider::before {{
    content: ""; position: absolute; width: 18px; height: 18px; left: 2px; top: 2px;
    background: #FFFFFF; border-radius: 50%; box-shadow: 0 1px 3px rgba(0,0,0,0.16);
    transition: transform .18s ease;
  }}
  .switch input:checked + .slider {{ background: var(--celadon); }}
  .switch input:checked + .slider::before {{ transform: translateX(18px); }}

  /* 词库与学习 */
  .topics-grid {{
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(146px, 1fr));
    gap: 8px;
    padding: 10px 0 14px;
  }}
  .topic-pill {{
    border: 1px solid var(--rule);
    background: #FAFBF9;
    border-radius: 10px;
    padding: 9px 11px;
    text-align: left;
    cursor: pointer;
    display: flex;
    flex-direction: column;
    gap: 3px;
    transition: all .15s ease;
  }}
  .topic-pill:hover {{ border-color: rgba(33, 122, 94, 0.35); }}
  .topic-pill.active {{ background: var(--celadon-soft); border-color: var(--celadon); }}
  .tp-title {{ font-size: 13px; font-weight: 600; color: var(--ink); }}
  .topic-pill.active .tp-title {{ color: var(--celadon); }}
  .tp-kws {{ font-size: 11px; color: var(--muted); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }}

  .word-bar {{ display: flex; gap: 8px; padding: 10px 0; }}
  .word-input {{
    flex: 1;
    border: 1px solid #DDE2DF;
    border-radius: 8px;
    padding: 7px 11px;
    font-size: 13px;
    background: #FFFFFF;
    outline: none;
  }}
  .word-input:focus {{ border-color: var(--celadon); }}
  .btn-soft {{
    border: none;
    background: var(--celadon);
    color: #FFFFFF;
    border-radius: 8px;
    padding: 7px 14px;
    font-size: 12.5px;
    font-weight: 500;
    cursor: pointer;
  }}
  .word-chips {{ display: flex; flex-wrap: wrap; gap: 6px; padding-bottom: 12px; }}
  .chip {{
    display: inline-flex; align-items: center; gap: 5px;
    background: var(--celadon-soft); color: var(--celadon);
    border-radius: 999px; padding: 4px 10px; font-size: 12px;
  }}
  .chip button {{ border: none; background: transparent; color: inherit; cursor: pointer; font-size: 13px; line-height: 1; }}

  .learn-list {{ display: flex; flex-direction: column; }}
  .learn-item {{
    display: flex; align-items: center; justify-content: space-between;
    gap: 12px; padding: 10px 0; border-top: 1px solid #EEF1EF;
  }}
  .learn-item:first-child {{ border-top: none; }}
  .learn-pair {{ font-size: 13.5px; font-weight: 500; }}
  .learn-arrow {{ color: var(--celadon); margin: 0 6px; }}
  .learn-meta {{ font-size: 11.5px; color: var(--muted); margin-top: 2px; }}
  .learn-actions {{ display: flex; gap: 6px; flex-shrink: 0; }}
  .btn-ghost {{
    border: 1px solid #D8DFDC; background: transparent; color: var(--ink);
    border-radius: 7px; padding: 4px 10px; font-size: 12px; cursor: pointer;
  }}
  .btn-ghost:hover {{ background: #F3F5F4; }}
  .btn-mini {{
    border: none; background: var(--celadon); color: #FFFFFF;
    border-radius: 7px; padding: 4px 10px; font-size: 12px; cursor: pointer;
  }}

  .pair-box {{ padding: 12px 0; }}
  .pair-label {{ font-size: 12px; color: var(--muted); margin-bottom: 4px; }}
  .pair-val {{ font-size: 13.5px; line-height: 1.55; background: #FAFBF9; border: 1px solid var(--rule); border-radius: 9px; padding: 9px 12px; }}
  .empty-note {{ padding: 14px 0; font-size: 12.5px; color: var(--muted); }}

  .recent-pick-row {{ display: flex; flex-wrap: wrap; align-items: center; gap: 6px; margin-top: 10px; }}
  .recent-fill-chip {{ cursor: pointer; border: 1px solid #E2E7E4; background: #F7F9F8; color: #3D4E48; font-size: 12px; padding: 3px 9px; border-radius: 999px; }}
  .recent-fill-chip:hover {{ background: #EAF2EE; border-color: #BDD3CA; color: #1F4E3D; }}
  .toast {{
    position: fixed; right: 20px; bottom: 18px;
    background: #1C2320; color: #FFFFFF; padding: 7px 14px;
    border-radius: 999px; font-size: 12.5px;
    opacity: 0; transform: translateY(6px); pointer-events: none;
    transition: all .2s ease;
  }}
  .toast.show {{ opacity: 1; transform: translateY(0); }}
</style>
</head>
<body>
  <aside class="sidebar">
    <div class="brand">
      <div class="brand-orb">
        <svg width="18" height="18" viewBox="0 0 36 36" fill="none" stroke="#FFFFFF" stroke-width="2.6" stroke-linecap="round">
          <path d="M8.0 11.0 Q 18.4 8.2, 28.4 9.6" opacity="0.88" />
          <path d="M4.2 18.2 Q 18.2 15.0, 32.0 16.8" />
          <path d="M7.6 25.4 Q 17.0 22.8, 26.8 24.2" opacity="0.88" />
        </svg>
      </div>
      <div>
        <div class="brand-name">Brisa 微风</div>
        <div class="brand-ver">v{html.escape(app_version)}</div>
      </div>
    </div>
    <button type="button" class="nav-btn active" data-tab="voice">
      <svg viewBox="0 0 24 24"><path d="M12 2a3 3 0 0 0-3 3v7a3 3 0 0 0 6 0V5a3 3 0 0 0-3-3Z"/><path d="M19 10v2a7 7 0 0 1-14 0v-2"/><line x1="12" x2="12" y1="19" y2="22"/></svg>
      <span>语音输入</span>
    </button>
    <button type="button" class="nav-btn" data-tab="vocab">
      <svg viewBox="0 0 24 24"><path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20"/><path d="M6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5v-15A2.5 2.5 0 0 1 6.5 2z"/></svg>
      <span>词库与学习</span>
      {learn_badge_html}
    </button>
    <button type="button" class="nav-btn" data-tab="raw">
      <svg viewBox="0 0 24 24"><path d="M3 7v6h6"/><path d="M21 17a9 9 0 0 0-9-9 9 9 0 0 0-6 2.3L3 13"/></svg>
      <span>历史原文</span>
    </button>
    <div class="sidebar-spacer"></div>
    <button type="button" class="close-native-btn" id="close-native-btn">完成</button>
  </aside>

  <main class="main">
    <section class="panel active" id="panel-voice">
      <h1 class="page-title">语音输入</h1>

      <div class="card">
        <div class="card-head">快捷键</div>
        <div class="row">
          <div class="row-info">
            <div class="row-title">长按模式</div>
            <div class="row-sub">按住说话，松手出字</div>
          </div>
          <div class="keycap-wrap">
            <select class="keycap-select" id="hold_key">{_opts_html(key_menu_opts, hold_key)}</select>
            <button type="button" class="keycap-clear" data-clear="hold_key" title="关闭">×</button>
          </div>
        </div>
        <div class="row">
          <div class="row-info">
            <div class="row-title">免按模式</div>
            <div class="row-sub">按一次开说，再按任意键结束</div>
          </div>
          <div class="keycap-wrap">
            <select class="keycap-select" id="toggle_key">{_opts_html(key_menu_opts, toggle_key)}</select>
            <button type="button" class="keycap-clear" data-clear="toggle_key" title="关闭">×</button>
          </div>
        </div>
      </div>

      <div class="card">
        <div class="row">
          <div class="row-info">
            <div class="row-title">麦克风</div>
            <div class="row-sub">自动避开蓝牙低质通话麦</div>
          </div>
          <select class="pill-select" id="mic_policy">{_opts_html(mic_items, mic_policy)}</select>
        </div>
        <div class="row">
          <div class="row-info">
            <div class="row-title">识别精度与速度</div>
            <div class="row-sub">按住短说极速出字，免按长说自动二遍精听</div>
          </div>
          <select class="pill-select" id="accuracy_mode">{_opts_html(accuracy_items, accuracy_mode)}</select>
        </div>
        <div class="row">
          <div class="row-info">
            <div class="row-title">智能文字整理</div>
            <div class="row-sub">自动排版与行业术语纠错</div>
          </div>
          <select class="pill-select" id="polish_mode">{_opts_html(polish_items, polish_mode)}</select>
        </div>
        <div class="row">
          <div class="row-info">
            <div class="row-title">按 ⌘+Z 恢复识别原文</div>
            <div class="row-sub">润色上屏后 15 秒内一键还原</div>
          </div>
          <label class="switch">
            <input type="checkbox" id="undo_restore_raw" {"checked" if undo_restore_raw else ""} />
            <span class="slider"></span>
          </label>
        </div>
        <div class="row">
          <div class="row-info">
            <div class="row-title">自动学习改错</div>
            <div class="row-sub">后台静默记住你的手改同音词</div>
          </div>
          <label class="switch">
            <input type="checkbox" id="auto_learn_edits" {"checked" if auto_learn_edits else ""} />
            <span class="slider"></span>
          </label>
        </div>
      </div>

      <div class="card">
        <div class="row">
          <div class="row-info">
            <div class="row-title">标点展示</div>
          </div>
          <select class="pill-select" id="punctuation_mode">{_opts_html(punct_items, punctuation_mode)}</select>
        </div>
        <div class="row">
          <div class="row-info">
            <div class="row-title">数字、英文前后空格</div>
          </div>
          <select class="pill-select" id="spacing_mode">{_opts_html(spacing_items, spacing_mode)}</select>
        </div>
      </div>
    </section>

    <section class="panel" id="panel-vocab">
      <h1 class="page-title">词库与自动学习</h1>

      <div class="card">
        <div class="card-head">手动记一条错词（微信 / 网页自动抓不到时点这里）</div>
        <div class="word-bar" style="gap:8px;align-items:center;">
          <input id="fix-wrong-input" class="word-input" placeholder="听错的词，如 于术" style="flex:1;" />
          <span class="learn-arrow" style="color:#7A8782;font-weight:600;">→</span>
          <input id="fix-right-input" class="word-input" placeholder="正确写法，如 宇树" style="flex:1;" />
          <button type="button" class="btn-soft" id="add-fix-btn">永久记住</button>
        </div>
        {recent_pick_block}
      </div>

      <div class="card">
        <div class="card-head">已自动学会的纠错（随时可撤销）</div>
        <div class="learn-list" id="learned-list"></div>
      </div>

      <div class="card" id="cand-card">
        <div class="card-head">待确认候选</div>
        <div class="learn-list" id="cand-list"></div>
      </div>

      <div class="card">
        <div class="card-head">常用高频词（公司名 / 人名 / 项目名）</div>
        <div class="word-bar">
          <input id="word-input" class="word-input" placeholder="输入专有名词，回车添加…" />
          <button type="button" class="btn-soft" id="add-word-btn">添加</button>
        </div>
        <div class="word-chips" id="word-chips"></div>
      </div>

      <div class="card">
        <div class="card-head">行业词库</div>
        <div class="topics-grid" id="topics-grid">{topics_html}</div>
      </div>
    </section>

    <section class="panel" id="panel-raw">
      <h1 class="page-title">历史原文</h1>
      <div class="card">
        <div class="card-head">最近一次语音识别对照</div>
        {undo_block}
      </div>
    </section>
  </main>

  <div class="toast" id="toast">已保存</div>

<script>
  const API_URL = {json.dumps(api_url)};
  const LEARN_API_URL = {json.dumps(learn_api_url)};
  const CSRF = {csrf_js};
  const KEY_SHORT = {key_short_map_json};
  const selectedTopics = new Set({selected_json});
  let customWords = {words_json};
  let learnedItems = {learned_json};
  let learnedCands = {cands_json};
  const toastEl = document.getElementById('toast');
  let toastTimer = null;

  function showToast(msg) {{
    toastEl.textContent = msg || '已保存';
    toastEl.classList.add('show');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => toastEl.classList.remove('show'), 1400);
  }}

  function syncClearButtons() {{
    ['hold_key', 'toggle_key'].forEach(id => {{
      const sel = document.getElementById(id);
      const btn = document.querySelector('[data-clear="' + id + '"]');
      if (sel && btn) btn.style.display = sel.value === 'off' ? 'none' : 'inline-block';
    }});
  }}
  syncClearButtons();

  async function savePatch(patch) {{
    try {{
      const headers = {{ 'Content-Type': 'application/json' }};
      if (CSRF) headers['X-AVI-CSRF'] = CSRF;
      const resp = await fetch(API_URL, {{
        method: 'POST',
        headers,
        body: JSON.stringify(patch),
      }});
      const data = await resp.json();
      if (data && data.prefs) {{
        if (data.prefs.hold_key) document.getElementById('hold_key').value = data.prefs.hold_key;
        if (data.prefs.toggle_key) document.getElementById('toggle_key').value = data.prefs.toggle_key;
        syncClearButtons();
      }}
      showToast('已保存');
    }} catch (e) {{
      showToast('保存失败，请确认 Brisa 正在运行');
    }}
  }}

  document.querySelectorAll('.nav-btn').forEach(btn => {{
    btn.addEventListener('click', () => {{
      document.querySelectorAll('.nav-btn').forEach(b => b.classList.remove('active'));
      document.querySelectorAll('.panel').forEach(p => p.classList.remove('active'));
      btn.classList.add('active');
      document.getElementById('panel-' + btn.dataset.tab).classList.add('active');
    }});
  }});

  ['hold_key', 'toggle_key', 'mic_policy', 'accuracy_mode', 'polish_mode', 'punctuation_mode', 'spacing_mode'].forEach(id => {{
    const el = document.getElementById(id);
    if (el) el.addEventListener('change', () => {{ syncClearButtons(); savePatch({{ [id]: el.value }}); }});
  }});
  document.querySelectorAll('.keycap-clear').forEach(btn => {{
    btn.addEventListener('click', () => {{
      const id = btn.dataset.clear;
      const el = document.getElementById(id);
      if (el) {{ el.value = 'off'; syncClearButtons(); savePatch({{ [id]: 'off' }}); }}
    }});
  }});
  const undoEl = document.getElementById('undo_restore_raw');
  if (undoEl) undoEl.addEventListener('change', () => savePatch({{ undo_restore_raw: undoEl.checked }}));
  const learnEl = document.getElementById('auto_learn_edits');
  if (learnEl) learnEl.addEventListener('change', () => savePatch({{ auto_learn_edits: learnEl.checked }}));

  async function learnAction(body) {{
    try {{
      const headers = {{ 'Content-Type': 'application/json' }};
      if (CSRF) headers['X-AVI-CSRF'] = CSRF;
      const resp = await fetch(LEARN_API_URL, {{ method: 'POST', headers, body: JSON.stringify(body) }});
      const data = await resp.json();
      if (data && Array.isArray(data.learned)) learnedItems = data.learned;
      if (data && Array.isArray(data.candidates)) learnedCands = data.candidates;
      renderLearning();
      showToast('已更新');
    }} catch (e) {{
      showToast('操作失败');
    }}
  }}

  function renderLearning() {{
    const badge = document.getElementById('learn-badge');
    const total = learnedItems.length + learnedCands.length;
    if (badge) {{
      badge.textContent = String(total);
      badge.style.display = total > 0 ? 'inline-block' : 'none';
    }}
    const candCard = document.getElementById('cand-card');
    const cBox = document.getElementById('cand-list');
    const lBox = document.getElementById('learned-list');
    if (candCard && cBox) {{
      cBox.innerHTML = '';
      if (!learnedCands.length) {{
        candCard.style.display = 'none';
      }} else {{
        candCard.style.display = 'block';
        learnedCands.forEach(item => {{
          const row = document.createElement('div');
          row.className = 'learn-item';
          const info = document.createElement('div');
          const pair = document.createElement('div');
          pair.className = 'learn-pair';
          const wEl = document.createElement('span'); wEl.textContent = item.wrong || '';
          const ar = document.createElement('span'); ar.className = 'learn-arrow'; ar.textContent = '→';
          const rEl = document.createElement('span'); rEl.textContent = item.right || '';
          pair.appendChild(wEl); pair.appendChild(ar); pair.appendChild(rEl);
          const meta = document.createElement('div');
          meta.className = 'learn-meta';
          meta.textContent = '捕捉 ' + (item.count || 1) + ' 次';
          info.appendChild(pair); info.appendChild(meta);
          row.appendChild(info);
          const acts = document.createElement('div'); acts.className = 'learn-actions';
          const okBtn = document.createElement('button'); okBtn.className = 'btn-mini'; okBtn.textContent = '记住';
          okBtn.onclick = () => learnAction({{ action: 'approve', key: item.key }});
          const noBtn = document.createElement('button'); noBtn.className = 'btn-ghost'; noBtn.textContent = '忽略';
          noBtn.onclick = () => learnAction({{ action: 'dismiss', key: item.key }});
          acts.appendChild(okBtn); acts.appendChild(noBtn);
          row.appendChild(acts);
          cBox.appendChild(row);
        }});
      }}
    }}
    if (lBox) {{
      lBox.innerHTML = '';
      if (!learnedItems.length) {{
        lBox.innerHTML = '<div class="empty-note">还没有自动学会的纠错。平时随手改掉同音错字后会自动出现在这里。</div>';
      }} else {{
        learnedItems.forEach(item => {{
          const row = document.createElement('div');
          row.className = 'learn-item';
          const srcLabel = item.source === 'voice_edit' ? '口语纠错' : (item.source === 'manual_add' ? '手动添加' : (item.source === 'user_approved' ? '手动确认' : '手改学习'));
          const info = document.createElement('div');
          const pair = document.createElement('div');
          pair.className = 'learn-pair';
          const wEl = document.createElement('span'); wEl.textContent = item.wrong || '';
          const ar = document.createElement('span'); ar.className = 'learn-arrow'; ar.textContent = '→';
          const rEl = document.createElement('span'); rEl.textContent = item.right || '';
          pair.appendChild(wEl); pair.appendChild(ar); pair.appendChild(rEl);
          const meta = document.createElement('div');
          meta.className = 'learn-meta';
          meta.textContent = srcLabel + ' · ' + (item.updated_at || '');
          info.appendChild(pair); info.appendChild(meta);
          row.appendChild(info);
          const acts = document.createElement('div'); acts.className = 'learn-actions';
          const rmBtn = document.createElement('button'); rmBtn.className = 'btn-ghost'; rmBtn.textContent = '撤销';
          rmBtn.onclick = () => learnAction({{ action: 'remove', wrong: item.wrong }});
          acts.appendChild(rmBtn);
          row.appendChild(acts);
          lBox.appendChild(row);
        }});
      }}
    }}
  }}
  renderLearning();

  const fixWrongEl = document.getElementById('fix-wrong-input');
  const fixRightEl = document.getElementById('fix-right-input');
  const addFixBtn = document.getElementById('add-fix-btn');
  async function submitManualFix() {{
    const w = (fixWrongEl && fixWrongEl.value || '').trim();
    const r = (fixRightEl && fixRightEl.value || '').trim();
    if (!w || !r || w === r) {{
      showToast('请填写不同的“听错词”和“正确写法”');
      return;
    }}
    await learnAction({{ action: 'add', wrong: w, right: r }});
    if (fixWrongEl) fixWrongEl.value = '';
    if (fixRightEl) fixRightEl.value = '';
    showToast('已永久记住：' + w + ' → ' + r);
  }}
  if (addFixBtn) addFixBtn.addEventListener('click', submitManualFix);
  if (fixRightEl) fixRightEl.addEventListener('keydown', e => {{ if (e.key === 'Enter') {{ e.preventDefault(); submitManualFix(); }} }});
  document.querySelectorAll('.recent-fill-chip').forEach(btn => {{
    btn.addEventListener('click', () => {{
      if (fixWrongEl) {{
        fixWrongEl.value = btn.dataset.text || '';
        fixWrongEl.focus();
        fixWrongEl.select();
      }}
    }});
  }});

  document.querySelectorAll('.topic-pill').forEach(el => {{
    el.addEventListener('click', () => {{
      const id = el.dataset.id;
      if (selectedTopics.has(id)) {{ selectedTopics.delete(id); el.classList.remove('active'); }}
      else {{ selectedTopics.add(id); el.classList.add('active'); }}
      savePatch({{ selected_topics: Array.from(selectedTopics) }});
    }});
  }});

  function renderWords() {{
    const box = document.getElementById('word-chips');
    box.innerHTML = '';
    customWords.forEach((w, idx) => {{
      const span = document.createElement('span');
      span.className = 'chip';
      span.textContent = w + ' ';
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.textContent = '×';
      btn.onclick = () => {{
        customWords.splice(idx, 1);
        renderWords();
        savePatch({{ custom_words: customWords }});
      }};
      span.appendChild(btn);
      box.appendChild(span);
    }});
  }}
  renderWords();

  function addWord() {{
    const inp = document.getElementById('word-input');
    const v = (inp.value || '').trim();
    if (!v || customWords.includes(v)) {{ inp.value = ''; return; }}
    customWords.push(v);
    inp.value = '';
    renderWords();
    savePatch({{ custom_words: customWords }});
  }}
  document.getElementById('add-word-btn').addEventListener('click', addWord);
  document.getElementById('word-input').addEventListener('keydown', e => {{ if (e.key === 'Enter') addWord(); }});

  const copyBtn = document.getElementById('copy-raw-btn');
  if (copyBtn) {{
    copyBtn.addEventListener('click', async () => {{
      const txt = document.getElementById('last-raw').textContent || '';
      let copied = false;
      try {{
        if (navigator.clipboard && navigator.clipboard.writeText) {{
          await navigator.clipboard.writeText(txt);
          copied = true;
        }}
      }} catch (e) {{}}
      if (!copied) {{
        try {{
          const ta = document.createElement('textarea');
          ta.value = txt;
          ta.style.position = 'fixed';
          ta.style.opacity = '0';
          document.body.appendChild(ta);
          ta.select();
          copied = document.execCommand('copy');
          document.body.removeChild(ta);
        }} catch (e) {{}}
      }}
      if (copied) showToast('已复制识别原文');
    }});
  }}

  const nativeHost = window.webkit && window.webkit.messageHandlers && window.webkit.messageHandlers.brisaHost;
  const closeNativeBtn = document.getElementById('close-native-btn');
  if (nativeHost && closeNativeBtn) {{
    closeNativeBtn.style.display = 'block';
    closeNativeBtn.addEventListener('click', () => nativeHost.postMessage('close'));
  }}
  document.addEventListener('keydown', (e) => {{
    if (e.key === 'Escape' && nativeHost) {{
      const tag = (document.activeElement && document.activeElement.tagName) || '';
      if (tag !== 'INPUT' && tag !== 'TEXTAREA' && tag !== 'SELECT') {{
        nativeHost.postMessage('close');
      }}
    }}
  }});
</script>
</body>
</html>"""
