"""无感手改学习与嘴上纠错闭环引擎（100% 本机隐私运行，零外发、零第三方依赖）

核心原理：
  1. 上屏后 12 秒无感观察（macOS AXUIElement）：
     - 仅在刚上屏的那一个聚焦输入框里快照文本，严禁碰密码框（AXSecureTextField）与无关打字；
     - 用前后锚点在输入框全文中精准定位刚才上屏的那句话，对比 2.5s~12s 内用户手改后的差异，
       提取局部替换对 (wrong, right)。
  2. 严格区分「纠错字」与「改主意」：
     - 使用 macOS 原生 Foundation.NSStringTransformMandarinToLatin 零依赖转拼音；
     - 剥离共同前后缀，只对真正改动的字计算音近度（兼容平翘舌、前后鼻音与 n/l 混淆）：
       * 「于术 → 宇树」「投盐 → 投研」「高领 → 高瓴」改动字读音几乎一致 → 高置信自动学会；
       * 「明天 → 后天」「蓝色 → 红色」「三点 → 四点」改动字读音完全无关 → 判定改主意，直接丢弃；
       * 跨中英改写（如「克沃斯 → CoWoS」）首次进「待确认候选」，若用户再次手改同一对则自动升级学会。
  3. 嘴上纠错永久记忆：
     - 配合「把刚才那个 X 改成 Y / 不是 X 应该是 Y」口语纠错，教一次直接永久记住。
"""

from __future__ import annotations

import difflib
import json
import logging
import os
import re
import threading
import time
from collections.abc import Callable
from pathlib import Path

log = logging.getLogger("avi.edit_learner")

DEFAULT_LEARNED_FILE = Path(__file__).resolve().parent.parent / "learned_corrections.json"

_HAS_CN_RE = re.compile(r"[\u4e00-\u9fff]")
_CLEAN_EDGE_RE = re.compile(r"^[\s，,。.！!？?：:；;\"'“”‘’()（）\[\]【】]+|[\s，,。.！!？?：:；;\"'“”‘’()（）\[\]【】]+$")
_PURE_NUM_TIME_RE = re.compile(r"^[0-9零一二两三四五六七八九十百千万亿点号月日年时分秒个只条次倍%元块万]+$")

# 绝不允许自动作为「错词」覆盖的日常高频中文词
_PROTECTED_CN: set[str] = {
    "如果", "所以", "因为", "但是", "然后", "而且", "或者", "虽然", "不过", "其实", "已经", "正在",
    "可以", "不能", "不要", "没有", "不是", "就是", "还是", "应该", "需要", "觉得", "感觉",
    "今天", "明天", "后天", "昨天", "前天", "现在", "以前", "以后", "时候", "时间", "地方",
    "问题", "办法", "结果", "我们", "你们", "他们", "自己", "大家", "别人", "这个", "那个",
    "这些", "那些", "什么", "怎么", "为什么", "公司", "项目", "产品", "用户", "市场", "工作",
    "系统", "平台", "功能", "数据", "信息", "内容", "手机", "电脑", "软件", "硬件", "视频",
    "音频", "图片", "文字", "文件", "界面", "窗口", "按钮", "价格", "成本", "收入", "利润",
    "增长", "下降", "变化", "情况", "状态", "效果", "体验", "方案", "朋友", "老板", "同事",
    "客户", "团队", "行业", "领域", "主题", "上午", "下午", "晚上", "早上", "中午", "周一",
    "周二", "周三", "周四", "周五", "周六", "周日", "星期", "红色", "蓝色", "绿色", "黑色",
    "白色", "黄色", "增加", "减少", "打开", "关闭", "开始", "结束", "同意", "拒绝", "确定",
    "取消", "苹果", "理想", "平安", "未来", "小米", "华为", "微信", "飞书", "抖音", "淘宝",
}

_PROTECTED_EN: set[str] = {
    "the", "and", "for", "with", "that", "this", "from", "are", "was", "were", "will", "would",
    "could", "should", "have", "has", "had", "not", "but", "all", "can", "may", "new", "now",
    "out", "who", "how", "why", "what", "when", "where", "which", "more", "most", "some", "over",
    "yes", "no", "ok", "good", "bad", "big", "small", "high", "low", "open", "close", "start",
    "stop", "add", "delete", "edit", "save", "file", "user", "bug", "case", "test", "code",
}

MAX_LEARNED_RULES = 200
MAX_CANDIDATES = 40


def _to_pinyin_plain(text: str) -> str:
    """使用 macOS 原生 Foundation 将中文转为无声调小写拼音（零依赖、0.05ms）。"""
    s = (text or "").strip()
    if not s:
        return ""
    try:
        import Foundation as _F

        ns = _F.NSString.stringWithString_(s)
        lat = ns.stringByApplyingTransform_reverse_(_F.NSStringTransformMandarinToLatin, False)
        if lat is None:
            return s.lower()
        clean = lat.stringByApplyingTransform_reverse_(_F.NSStringTransformStripDiacritics, False)
        return str(clean or lat).lower().strip()
    except Exception:
        return s.lower().strip()


def _normalize_fuzzy_pinyin(py: str) -> str:
    """归一化汉语语音常见模糊音（平翘舌 zh/z, ch/c, sh/s；前后鼻音 ing/in, eng/en, ang/an；l/n）。"""
    syllables = [x for x in re.split(r"[\s']+", (py or "").lower().strip()) if x]
    normed: list[str] = []
    for syl in syllables:
        s = syl
        for a, b in (("zh", "z"), ("ch", "c"), ("sh", "s")):
            if s.startswith(a):
                s = b + s[len(a) :]
                break
        if s.startswith("n") and len(s) >= 2:
            s = "l" + s[1:]
        for a, b in (("ing", "in"), ("eng", "en"), ("ang", "an")):
            if s.endswith(a):
                s = s[: -len(a)] + b
                break
        normed.append(s)
    return " ".join(normed)


def _strip_shared_affixes(a: str, b: str) -> tuple[str, str]:
    """剥离前后完全相同的字，只留真正被用户改掉的核心差异部分（防止“明天→后天”因共享“天”虚高）。"""
    i = 0
    while i < len(a) and i < len(b) and a[i] == b[i]:
        i += 1
    j = 0
    while j < (len(a) - i) and j < (len(b) - i) and a[len(a) - 1 - j] == b[len(b) - 1 - j]:
        j += 1
    ca = a[i : len(a) - j] if j > 0 else a[i:]
    cb = b[i : len(b) - j] if j > 0 else b[i:]
    return ca, cb


def phonetic_similarity(wrong: str, right: str) -> float:
    """计算改动核心字的读音相似度（0.0 ~ 1.0）。"""
    w_diff, r_diff = _strip_shared_affixes(wrong, right)
    if not w_diff or not r_diff:
        return 0.0
    pw = _normalize_fuzzy_pinyin(_to_pinyin_plain(w_diff))
    pr = _normalize_fuzzy_pinyin(_to_pinyin_plain(r_diff))
    if not pw or not pr:
        return 0.0
    # 若拼音未成功转成 ASCII（非 macOS 降级环境），返回 0.0 避免误判
    if not pw.isascii() or not pr.isascii():
        return 0.0
    if pw == pr:
        return 1.0
    sw = pw.split()
    sr = pr.split()
    if len(sw) == len(sr) and sw:
        # 逐音节对比：任一音节声母完全无关且字面不同时拉低分，避免“蓝→红”误判
        sims = [difflib.SequenceMatcher(None, x, y).ratio() for x, y in zip(sw, sr)]
        if min(sims) < 0.45:
            return round(min(sims), 3)
        return round(sum(sims) / len(sims), 3)
    return round(difflib.SequenceMatcher(None, pw.replace(" ", ""), pr.replace(" ", "")).ratio(), 3)


def _is_safe_wrong_token(wrong: str) -> bool:
    w = (wrong or "").strip()
    if len(w) < 2 or len(w) > 10:
        return False
    if w in _PROTECTED_CN or w.lower() in _PROTECTED_EN:
        return False
    if _PURE_NUM_TIME_RE.match(w):
        return False
    return True


def _is_proper_en_term(term: str) -> bool:
    t = (term or "").strip()
    if not t or not t.isascii() or len(t) < 2 or len(t) > 20 or " " in t:
        return False
    if t.lower() in _PROTECTED_EN:
        return False
    return (
        (t.isupper() and 2 <= len(t) <= 6)
        or any(c.isdigit() for c in t)
        or "-" in t
        or any(c.isupper() for c in t[1:])
        or (t[0].isupper() and len(t) >= 4)
    )


def _normalize_fullwidth_ascii(s: str) -> str:
    """将中文输入法偶发打出的全角英文字母与数字归一化为标准半角（如 ｍｕｓｅ → muse）。"""
    out: list[str] = []
    for ch in s:
        code = ord(ch)
        if 0xFF01 <= code <= 0xFF5E:
            out.append(chr(code - 0xFEE0))
        else:
            out.append(ch)
    return "".join(out)


def classify_edit_pair(wrong: str, right: str, *, seen_count: int = 1) -> tuple[str, str, float]:
    """判定用户手改对 (wrong, right) 属于：
      - ("auto", reason, score): 高置信语音同音/近音错词或专有词拼写修正，直接永久学会；
      - ("candidate", reason, score): 拿不准（如首次跨中英改写），放入待确认候选；
      - ("ignore", reason, score): 改主意/改数字/受保护日常词，直接忽略绝不污染词库。
    """
    w = _CLEAN_EDGE_RE.sub("", _normalize_fullwidth_ascii((wrong or "").strip()))
    r = _CLEAN_EDGE_RE.sub("", _normalize_fullwidth_ascii((right or "").strip()))
    if not w or not r or w == r:
        return "ignore", "same_or_empty", 0.0
    if not _is_safe_wrong_token(w) or len(r) < 2 or len(r) > 16:
        return "ignore", "unsafe_or_length", 0.0
    if _PURE_NUM_TIME_RE.match(r):
        return "ignore", "numeric_change", 0.0

    w_has_cn = bool(_HAS_CN_RE.search(w))
    r_has_cn = bool(_HAS_CN_RE.search(r))

    # 1) 纯英文拼写修正（如 Cowos → CoWoS、Alchemor → Alchemore）
    if not w_has_cn and not r_has_cn:
        if not _is_proper_en_term(r):
            return "ignore", "common_en_word", 0.0
        sim = difflib.SequenceMatcher(None, w.lower(), r.lower()).ratio()
        if sim >= 0.72 or seen_count >= 2:
            return "auto", "en_spelling_fix", round(sim, 3)
        if sim >= 0.50:
            return "candidate", "en_possible_fix", round(sim, 3)
        return "ignore", "en_unrelated", round(sim, 3)

    # 2) 跨中英改写（如 克沃斯 → CoWoS、买它 → Meta、阿尔克摩 → Alchemore）
    if w_has_cn and not r_has_cn:
        if not _is_proper_en_term(r):
            return "ignore", "cross_lang_common_en", 0.0
        if seen_count >= 2:
            return "auto", "repeated_cross_lang_fix", 0.90
        return "candidate", "cross_lang_first_seen", 0.65

    # 3) 英文改回中文（偶发 ASR 把中文听成英文短词）
    if not w_has_cn and r_has_cn:
        if seen_count >= 2:
            return "auto", "repeated_en_to_cn_fix", 0.85
        return "candidate", "en_to_cn_first_seen", 0.60

    # 4) 纯中文修改：最关键防线——严格按改动核心字的拼音相似度区分「纠错字」与「改主意」
    if abs(len(w) - len(r)) > 1:
        return "ignore", "length_mismatch", 0.0
    sim = phonetic_similarity(w, r)
    if sim >= 0.75:
        return "auto", "cn_homophone_fix", sim
    if seen_count >= 2 and sim >= 0.50:
        return "auto", "repeated_near_homophone", sim
    if sim >= 0.52:
        return "candidate", "cn_near_sound", sim
    return "ignore", "semantic_rewrite", sim


def _locate_edited_segment(
    inserted_text: str,
    after_full_text: str,
    *,
    baseline_full_text: str = "",
) -> str | None:
    """在输入框全文中精准切片出刚才上屏句子对应的修改后片段，避免多句同框时旧文干扰 diff。"""
    ins = (inserted_text or "").strip()
    full = after_full_text or ""
    if not ins or not full:
        return None
    if ins in full:
        return ins  # 未被修改

    # 优先利用落字瞬间的完整基线全文剥离前后未改动旧文（对多句同框如「前文 + 新句」100% 精准）
    if baseline_full_text and ins in baseline_full_text:
        pos = baseline_full_text.rfind(ins)
        before_ctx = baseline_full_text[:pos]
        after_ctx = baseline_full_text[pos + len(ins) :]
        s_idx = 0
        if before_ctx:
            if full.startswith(before_ctx):
                s_idx = len(before_ctx)
            else:
                anchor_b = before_ctx[-16:]
                b_pos = full.rfind(anchor_b)
                if b_pos >= 0:
                    s_idx = b_pos + len(anchor_b)
        e_idx = len(full)
        if after_ctx:
            if full.endswith(after_ctx) and len(full) - len(after_ctx) >= s_idx:
                e_idx = len(full) - len(after_ctx)
            else:
                anchor_a = after_ctx[:16]
                a_pos = full.find(anchor_a, s_idx)
                if a_pos >= s_idx:
                    e_idx = a_pos
        sliced = full[s_idx:e_idx].strip()
        if sliced and abs(len(sliced) - len(ins)) <= max(16, len(ins)):
            return sliced

    # 输入框总长度与刚上屏句子几乎相等时，直接全文对比
    if len(full.strip()) <= len(ins) + 6:
        return full.strip()

    # 用上屏文本的前 2~4 字或后 2~4 字作锚点在尾部 600 字范围内定位
    tail = full[-600:]
    prefix_len = min(4, max(2, len(ins) // 3))
    suffix_len = min(4, max(2, len(ins) // 3))
    p_idx = tail.rfind(ins[:prefix_len])
    s_idx = tail.rfind(ins[-suffix_len:])

    if p_idx >= 0 and s_idx >= p_idx:
        end = s_idx + suffix_len
        if (end - p_idx) <= len(ins) + 24:
            return tail[p_idx:end].strip()
    if p_idx >= 0:
        return tail[p_idx : p_idx + len(ins) + 12].strip()
    if s_idx >= 0:
        start = max(0, s_idx + suffix_len - len(ins) - 12)
        return tail[start : s_idx + suffix_len].strip()
    if len(full.strip()) <= max(len(ins) * 2 + 20, 80):
        return full.strip()
    return None


# 精简高频虚词/动词边界字，单字纠错扩词时优先向实词邻居扩展（例如 下[雨→宇]树 优先扩成 雨树→宇树，而非 下雨→下宇）
_WEAK_BOUNDARY_CHARS = set("的一是在不了有和这中上个我以要他来用们到地于出就对成会可下过说而方后多定行去把好开它还因其些然前外那也都很没给被从向跟比与及把让叫看听写打发做弄搞改换")


def extract_edit_pairs(
    inserted_text: str,
    after_full_text: str,
    *,
    baseline_full_text: str = "",
) -> list[tuple[str, str]]:
    """对比刚上屏文本与用户手改后的输入框文本，提取干净的词级局部替换对 (wrong, right)。"""
    ins = (inserted_text or "").strip()
    seg = _locate_edited_segment(ins, after_full_text, baseline_full_text=baseline_full_text)
    if not ins or not seg or ins == seg:
        return []
    # 整句大幅重写或删光则视为改主意，不提取
    overall_sim = difflib.SequenceMatcher(None, ins, seg).ratio()
    if overall_sim < 0.45:
        return []

    pairs: list[tuple[str, str]] = []
    sm = difflib.SequenceMatcher(None, ins, seg)
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag != "replace":
            continue
        wi1, wi2, rj1, rj2 = i1, i2, j1, j2
        # 单字替换（如 投[盐→研]、下[雨→宇]树）：优先向非虚词/实词邻居扩词，避免拼出「下雨→下宇」类误伤词
        if (wi2 - wi1) == 1 and (rj2 - rj1) == 1:
            can_left = wi1 > 0 and rj1 > 0 and ins[wi1 - 1] == seg[rj1 - 1] and bool(_HAS_CN_RE.match(ins[wi1 - 1]))
            can_right = wi2 < len(ins) and rj2 < len(seg) and ins[wi2] == seg[rj2] and bool(_HAS_CN_RE.match(ins[wi2]))
            left_weak = can_left and ins[wi1 - 1] in _WEAK_BOUNDARY_CHARS
            right_weak = can_right and ins[wi2] in _WEAK_BOUNDARY_CHARS
            if can_right and (not can_left or (left_weak and not right_weak)):
                wi2 += 1
                rj2 += 1
            elif can_left:
                wi1 -= 1
                rj1 -= 1
        wrong = _CLEAN_EDGE_RE.sub("", ins[wi1:wi2])
        right = _CLEAN_EDGE_RE.sub("", seg[rj1:rj2])
        if not wrong or not right or wrong == right:
            continue
        if 2 <= len(wrong) <= 10 and 2 <= len(right) <= 16:
            pairs.append((wrong, right))
    return pairs[:3]


class LearnedCorrectionsStore:
    """持久化存储本机学会的纠错对与待确认候选（0600 本机私有，绝不外发）。"""

    def __init__(self, path: Path | None = None) -> None:
        self._path = path or DEFAULT_LEARNED_FILE
        self._lock = threading.Lock()
        self._mtime = -1.0
        self._cache: dict = self._empty()

    @staticmethod
    def _empty() -> dict:
        return {
            "updated_at": "",
            "learned": {},       # wrong -> {"right": str, "source": str, "count": int, "updated_at": str}
            "candidates": {},    # "wrong=>right" -> {"wrong": str, "right": str, "reason": str, "score": float, "count": int, "updated_at": str}
            "rejected": [],      # 用户主动撤销/拒绝过的 "wrong=>right"，不再重复自动学
        }

    def _load_locked(self) -> dict:
        if not self._path.exists():
            return self._empty()
        try:
            mt = self._path.stat().st_mtime
            if mt == self._mtime:
                return self._cache
            raw = json.loads(self._path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                data = self._empty()
                data["updated_at"] = str(raw.get("updated_at") or "")
                if isinstance(raw.get("learned"), dict):
                    data["learned"] = raw["learned"]
                if isinstance(raw.get("candidates"), dict):
                    data["candidates"] = raw["candidates"]
                if isinstance(raw.get("rejected"), list):
                    data["rejected"] = [str(x) for x in raw["rejected"][-100:]]
                self._cache = data
                self._mtime = mt
                return data
        except Exception as e:
            log.warning("读取自动学习词库失败: %s", e)
        return self._empty()

    def _save_locked(self, data: dict) -> None:
        data["updated_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
        # 控量防膨胀
        if len(data["learned"]) > MAX_LEARNED_RULES:
            items = sorted(data["learned"].items(), key=lambda kv: str(kv[1].get("updated_at", "")), reverse=True)
            data["learned"] = dict(items[:MAX_LEARNED_RULES])
        if len(data["candidates"]) > MAX_CANDIDATES:
            items = sorted(data["candidates"].items(), key=lambda kv: str(kv[1].get("updated_at", "")), reverse=True)
            data["candidates"] = dict(items[:MAX_CANDIDATES])
        try:
            tmp = self._path.with_suffix(".tmp")
            fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            os.replace(tmp, self._path)
            self._cache = data
            self._mtime = self._path.stat().st_mtime
        except Exception as e:
            log.warning("写入自动学习词库失败: %s", e)

    def get_snapshot(self) -> dict:
        with self._lock:
            d = self._load_locked()
            learned_list = [
                {
                    "wrong": w,
                    "right": str(info.get("right") or ""),
                    "source": str(info.get("source") or "auto_edit"),
                    "count": int(info.get("count") or 1),
                    "updated_at": str(info.get("updated_at") or ""),
                }
                for w, info in sorted(
                    d["learned"].items(),
                    key=lambda kv: str(kv[1].get("updated_at") or ""),
                    reverse=True,
                )
                if isinstance(info, dict) and info.get("right")
            ]
            cand_list = [
                {
                    "key": k,
                    "wrong": str(info.get("wrong") or ""),
                    "right": str(info.get("right") or ""),
                    "reason": str(info.get("reason") or ""),
                    "count": int(info.get("count") or 1),
                    "updated_at": str(info.get("updated_at") or ""),
                }
                for k, info in sorted(
                    d["candidates"].items(),
                    key=lambda kv: str(kv[1].get("updated_at") or ""),
                    reverse=True,
                )
                if isinstance(info, dict) and info.get("wrong") and info.get("right")
            ]
            return {"learned": learned_list, "candidates": cand_list, "updated_at": d.get("updated_at") or ""}

    def get_replacements(self) -> dict[str, str]:
        with self._lock:
            d = self._load_locked()
            out: dict[str, str] = {}
            for w, info in d["learned"].items():
                if isinstance(info, dict):
                    r = str(info.get("right") or "").strip()
                    if w and r and _HAS_CN_RE.search(w):
                        out[w] = r
            return out

    def get_casing_terms(self) -> dict[str, str]:
        with self._lock:
            d = self._load_locked()
            out: dict[str, str] = {}
            for w, info in d["learned"].items():
                if isinstance(info, dict):
                    r = str(info.get("right") or "").strip()
                    if r and r.isascii() and _is_proper_en_term(r):
                        out[r.lower()] = r
                        if w.isascii() and w.lower() != r.lower():
                            out[w.lower()] = r
            return out

    def get_hotwords(self, limit: int = 12) -> list[str]:
        with self._lock:
            d = self._load_locked()
            items = sorted(
                d["learned"].items(),
                key=lambda kv: (int(kv[1].get("count") or 1), str(kv[1].get("updated_at") or "")),
                reverse=True,
            )
            out: list[str] = []
            seen: set[str] = set()
            for _, info in items:
                r = str(info.get("right") or "").strip()
                if r and r.lower() not in seen:
                    seen.add(r.lower())
                    out.append(r)
                    if len(out) >= limit:
                        break
            return out

    def observe_pair(self, wrong: str, right: str, *, source: str = "manual_edit", force_auto: bool = False) -> tuple[str, str, str]:
        """接收一对观察到的改写 (wrong, right)，返回 (decision, clean_wrong, clean_right)。"""
        w = _CLEAN_EDGE_RE.sub("", (wrong or "").strip())
        r = _CLEAN_EDGE_RE.sub("", (right or "").strip())
        pair_key = f"{w}=>{r}"
        with self._lock:
            d = self._load_locked()
            if pair_key in d["rejected"]:
                return "ignore", w, r

            prev_cand = d["candidates"].get(pair_key)
            seen_count = (int(prev_cand.get("count") or 0) + 1) if isinstance(prev_cand, dict) else 1
            if w in d["learned"] and d["learned"][w].get("right") == r:
                d["learned"][w]["count"] = int(d["learned"][w].get("count") or 1) + 1
                d["learned"][w]["updated_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
                self._save_locked(d)
                return "already_learned", w, r

            if force_auto:
                if not _is_safe_wrong_token(w) or not r or w == r or len(r) > 16:
                    return "ignore", w, r
                decision, reason, score = "auto", "explicit_voice_fix", 1.0
            else:
                decision, reason, score = classify_edit_pair(w, r, seen_count=seen_count)

            now_str = time.strftime("%Y-%m-%d %H:%M:%S")
            if decision == "auto":
                d["candidates"].pop(pair_key, None)
                d["learned"][w] = {
                    "right": r,
                    "source": source,
                    "reason": reason,
                    "score": score,
                    "count": seen_count,
                    "updated_at": now_str,
                }
                self._save_locked(d)
                log.info("🧠 自动学会新纠错: %s → %s (%s, score=%.2f)", w, r, reason, score)
                return "auto", w, r

            if decision == "candidate":
                d["candidates"][pair_key] = {
                    "wrong": w,
                    "right": r,
                    "reason": reason,
                    "score": score,
                    "count": seen_count,
                    "updated_at": now_str,
                }
                self._save_locked(d)
                return "candidate", w, r

            return "ignore", w, r

    def approve_candidate(self, pair_key: str) -> tuple[bool, str, str]:
        with self._lock:
            d = self._load_locked()
            cand = d["candidates"].pop(pair_key, None)
            if not isinstance(cand, dict):
                return False, "", ""
            w = str(cand.get("wrong") or "").strip()
            r = str(cand.get("right") or "").strip()
            if not w or not r:
                return False, "", ""
            d["learned"][w] = {
                "right": r,
                "source": "user_approved",
                "reason": "approved_candidate",
                "score": float(cand.get("score") or 1.0),
                "count": int(cand.get("count") or 1),
                "updated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            }
            self._save_locked(d)
            return True, w, r

    def dismiss_candidate(self, pair_key: str) -> bool:
        with self._lock:
            d = self._load_locked()
            removed = d["candidates"].pop(pair_key, None) is not None
            if pair_key and pair_key not in d["rejected"]:
                d["rejected"].append(pair_key)
            if removed:
                self._save_locked(d)
            return removed

    def add_manual_rule(self, wrong: str, right: str) -> tuple[bool, str, str]:
        """用户通过设置面板手动录入「错词 → 正词」永久纠错规则（补齐受限 App 无法自动读输入框的盲区）。"""
        w = _normalize_fullwidth_ascii(str(wrong or "")).strip(" \t\r\n")
        r = _normalize_fullwidth_ascii(str(right or "")).strip(" \t\r\n")
        if not w or not r or w == r:
            return False, "", ""
        if len(w) > 24 or len(r) > 32 or any(c in w or c in r for c in "\n\r。！？"):
            return False, "", ""
        pk = f"{w}=>{r}"
        with self._lock:
            d = self._load_locked()
            d["candidates"].pop(pk, None)
            if pk in d["rejected"]:
                d["rejected"].remove(pk)
            prev = d["learned"].get(w) or {}
            d["learned"][w] = {
                "right": r,
                "source": "manual_add",
                "reason": "user_manual_add",
                "score": 1.0,
                "count": int(prev.get("count") or 0) + 1,
                "updated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            }
            self._save_locked(d)
            log.info("🧠 手动记住专属纠错: %s → %s", w, r)
            return True, w, r

    def remove_learned(self, wrong: str) -> bool:
        with self._lock:
            d = self._load_locked()
            info = d["learned"].pop(wrong, None)
            if isinstance(info, dict):
                pk = f"{wrong}=>{info.get('right', '')}"
                if pk not in d["rejected"]:
                    d["rejected"].append(pk)
                self._save_locked(d)
                return True
            return False


_ELECTRON_APP_HINTS = (
    "antigravity",
    "cursor",
    "code",
    "electron",
    "chrome",
    "arc",
    "brave",
    "edge",
    "slack",
    "feishu",
    "lark",
    "dingtalk",
    "wechat",
    "微信",
    "notion",
    "discord",
)
_manual_ax_enabled_pids: set[int] = set()


def _ensure_frontmost_manual_ax() -> tuple[str, int, object | None]:
    """对 Electron / Chromium 应用使用 kCFBooleanTrue 开启 AXManualAccessibility，返回 (app_name, pid, app_elem)。"""
    try:
        import AppKit
        import ApplicationServices as AS
        import CoreFoundation as CF

        front = AppKit.NSWorkspace.sharedWorkspace().frontmostApplication()
        if front is None:
            return "", 0, None
        app_name = str(front.localizedName() or "")
        pid = int(front.processIdentifier() or 0)
        if pid <= 0:
            return app_name, 0, None
        app_elem = AS.AXUIElementCreateApplication(pid)
        low = app_name.lower()
        if pid not in _manual_ax_enabled_pids and any(k in low for k in _ELECTRON_APP_HINTS):
            AS.AXUIElementSetAttributeValue(app_elem, "AXManualAccessibility", CF.kCFBooleanTrue)
            AS.AXUIElementSetAttributeValue(app_elem, "AXEnhancedUserInterface", CF.kCFBooleanTrue)
            _manual_ax_enabled_pids.add(pid)
        return app_name, pid, app_elem
    except Exception:
        return "", 0, None


_ZW_CHARS_RE = re.compile(r"[\u200b\u200c\u200d\ufeff]")


def _normalize_ax_text(s: str | None) -> str:
    if not s:
        return ""
    return _ZW_CHARS_RE.sub("", s).replace("\r\n", "\n").replace("\r", "\n")


def _lift_to_text_container(elem: object) -> object:
    """Electron/Lexical 富文本框聚焦点常落在子 AXStaticText/AXGroup，向上提升至外层 AXTextArea/AXTextField。"""
    if elem is None:
        return None
    try:
        import ApplicationServices as AS

        cur = elem
        for _ in range(4):
            e_r, role = AS.AXUIElementCopyAttributeValue(cur, "AXRole", None)
            role_s = str(role or "") if e_r == 0 else ""
            if role_s in ("AXTextArea", "AXTextField", "AXComboBox"):
                return cur
            if role_s not in ("AXStaticText", "AXGroup", "AXGenericElement", ""):
                return elem
            e_p, parent = AS.AXUIElementCopyAttributeValue(cur, "AXParent", None)
            if e_p != 0 or parent is None:
                break
            cur = parent
    except Exception:
        pass
    return elem


def _collect_children_text(elem: object, max_depth: int = 8, max_nodes: int = 160) -> str:
    """针对 contenteditable / Electron 富文本框（AXValue 为空但深层子节点是 AXStaticText），递归拼接内部文本。"""
    try:
        import ApplicationServices as AS

        parts: list[str] = []
        visited = 0

        def _walk(node, depth: int) -> None:
            nonlocal visited
            if depth > max_depth or visited >= max_nodes:
                return
            visited += 1
            e_r, role = AS.AXUIElementCopyAttributeValue(node, "AXRole", None)
            role_s = str(role or "") if e_r == 0 else ""
            if role_s == "AXStaticText":
                e_v, val = AS.AXUIElementCopyAttributeValue(node, "AXValue", None)
                if e_v == 0 and isinstance(val, str) and val:
                    parts.append(val)
                    return
                e_t, title = AS.AXUIElementCopyAttributeValue(node, "AXTitle", None)
                if e_t == 0 and isinstance(title, str) and title:
                    parts.append(title)
                    return
            elif depth > 0 and role_s in ("AXTextArea", "AXTextField"):
                e_v, val = AS.AXUIElementCopyAttributeValue(node, "AXValue", None)
                if e_v == 0 and isinstance(val, str) and val:
                    parts.append(val)
                    return
            e_c, children = AS.AXUIElementCopyAttributeValue(node, "AXChildren", None)
            if e_c == 0 and children:
                for ch in list(children)[:24]:
                    _walk(ch, depth + 1)

        _walk(elem, 0)
        return _normalize_ax_text("".join(parts))
    except Exception:
        return ""


def _read_element_value_macos(elem: object) -> str | None:
    if elem is None:
        return None
    try:
        import ApplicationServices as AS

        err_v, val = AS.AXUIElementCopyAttributeValue(elem, "AXValue", None)
        if err_v == 0 and isinstance(val, str) and _normalize_ax_text(val):
            return _normalize_ax_text(val)
        # 回退 1：AXNumberOfCharacters + AXStringForRange
        err_n, nchars = AS.AXUIElementCopyAttributeValue(elem, "AXNumberOfCharacters", None)
        if err_n == 0 and isinstance(nchars, int) and 0 < nchars <= 4000:
            try:
                import CoreFoundation as CF

                rng = AS.AXValueCreate(AS.kAXValueCFRangeType, CF.CFRangeMake(0, nchars))
                if rng is not None:
                    err_s, sval = AS.AXUIElementCopyParameterizedAttributeValue(elem, "AXStringForRange", rng, None)
                    if err_s == 0 and isinstance(sval, str) and _normalize_ax_text(sval):
                        return _normalize_ax_text(sval)
            except Exception:
                pass
        # 回退 2：Electron/Chromium contenteditable 的深层 AXChildren (AXStaticText)
        child_txt = _collect_children_text(elem)
        if child_txt:
            return child_txt
        if err_v == 0 and isinstance(val, str):
            return _normalize_ax_text(val)
        return None
    except Exception:
        return None


def _get_focused_element_macos() -> tuple[object | None, int, str]:
    """同时尝试 app_elem.AXFocusedUIElement 与 sys_elem.AXFocusedUIElement，兼容 Electron 与原生应用。"""
    import ApplicationServices as AS

    app_name, _, app_elem = _ensure_frontmost_manual_ax()
    last_err = -25204
    if app_elem is not None:
        err_a, foc_a = AS.AXUIElementCopyAttributeValue(app_elem, "AXFocusedUIElement", None)
        if err_a == 0 and foc_a is not None:
            return _lift_to_text_container(foc_a), 0, app_name
        last_err = int(err_a)
    sys_elem = AS.AXUIElementCreateSystemWide()
    err_s, foc_s = AS.AXUIElementCopyAttributeValue(sys_elem, "AXFocusedUIElement", None)
    if err_s == 0 and foc_s is not None:
        return _lift_to_text_container(foc_s), 0, app_name
    return None, int(err_s if err_s != 0 else last_err), app_name


def read_focused_text_macos() -> tuple[str | None, object | None]:
    """只读获取当前聚焦输入框的文本（自动适配 Electron/Chromium，严禁读取密码框 AXSecureTextField）。"""
    try:
        import ApplicationServices as AS

        focused, err, _ = _get_focused_element_macos()
        if err != 0 or focused is None:
            return None, None
        _, role = AS.AXUIElementCopyAttributeValue(focused, "AXRole", None)
        _, subrole = AS.AXUIElementCopyAttributeValue(focused, "AXSubrole", None)
        role_s = str(role or "")
        sub_s = str(subrole or "")
        if "Secure" in role_s or "Secure" in sub_s or "Password" in sub_s:
            return None, None
        val = _read_element_value_macos(focused)
        return val, focused
    except Exception:
        return None, None


def diagnose_ax_readability() -> dict:
    """只读自检当前进程 AX 权限与前台输入框可读状态（绝不返回任何文本内容，仅供自检诊断）。"""
    info: dict = {
        "ax_trusted": False,
        "frontmost_app": "",
        "focused_err": None,
        "role": "",
        "subrole": "",
        "val_readable": False,
        "val_len": 0,
        "app_win_err": None,
    }
    try:
        import ApplicationServices as AS

        info["ax_trusted"] = bool(AS.AXIsProcessTrusted())
        app_name, pid, app_elem = _ensure_frontmost_manual_ax()
        info["frontmost_app"] = app_name
        info["frontmost_pid"] = pid
        if app_elem is not None:
            ew, _ = AS.AXUIElementCopyAttributeValue(app_elem, "AXFocusedWindow", None)
            info["app_win_err"] = int(ew)
        focused, err, _ = _get_focused_element_macos()
        info["focused_err"] = int(err)
        if err != 0 or focused is None:
            return info
        _, role = AS.AXUIElementCopyAttributeValue(focused, "AXRole", None)
        _, subrole = AS.AXUIElementCopyAttributeValue(focused, "AXSubrole", None)
        info["role"] = str(role or "")
        info["subrole"] = str(subrole or "")
        if "Secure" in info["role"] or "Secure" in info["subrole"]:
            info["val_readable"] = False
            return info
        val = _read_element_value_macos(focused)
        if isinstance(val, str):
            info["val_readable"] = True
            info["val_len"] = len(val)
    except Exception as e:
        info["error"] = str(e)
    return info


class UserEditObserver:
    """语音刚上屏后的 45 秒无感手改观察器：0.35s 轻频轮询，支持改完立刻按回车发消息前也精准捕获。"""

    def __init__(
        self,
        store: LearnedCorrectionsStore,
        on_learned: Callable[[str, str], None] | None = None,
        is_enabled: Callable[[], bool] | None = None,
    ) -> None:
        self._store = store
        self._on_learned = on_learned
        self._is_enabled = is_enabled
        self._lock = threading.Lock()
        self._gen = 0

    def cancel_active(self) -> None:
        with self._lock:
            self._gen += 1

    def watch_after_insert(self, inserted_text: str, *, window_sec: float = 45.0) -> None:
        txt = (inserted_text or "").strip()
        if len(txt) < 2:
            return
        if self._is_enabled is not None and not self._is_enabled():
            return

        with self._lock:
            self._gen += 1
            my_gen = self._gen

        def _matches_baseline(ins_norm: str, base_norm: str) -> bool:
            if not base_norm:
                return False
            if ins_norm in base_norm:
                return True
            if len(ins_norm) >= 8:
                head = ins_norm[:4]
                tail = ins_norm[-4:]
                if head in base_norm and tail in base_norm:
                    return True
            return False

        def _worker() -> None:
            txt_norm = _normalize_ax_text(txt)
            baseline_val: str | None = None
            elem: object | None = None
            # Electron / 富文本编辑器 AX 树有 200~600ms 异步刷新延迟，分 4 次尝试读取刚落字的基线
            for wait_s in (0.20, 0.28, 0.35, 0.42):
                time.sleep(wait_s)
                with self._lock:
                    if self._gen != my_gen:
                        return
                v_try, e_try = read_focused_text_macos()
                v_norm = _normalize_ax_text(v_try)
                if e_try is not None and _matches_baseline(txt_norm, v_norm):
                    baseline_val, elem = v_norm, e_try
                    break
                if e_try is not None and elem is None:
                    elem = e_try
                    baseline_val = v_norm

            if elem is None or not baseline_val or not _matches_baseline(txt_norm, baseline_val):
                log.info(
                    "🧠 手改观察跳过: 前台输入框未暴露刚上屏文本 (has_elem=%s, base_len=%d, ins_len=%d)",
                    elem is not None,
                    len(baseline_val or ""),
                    len(txt_norm),
                )
                return

            log.info("🧠 手改观察已启动 (base_len=%d, ins_len=%d, window=%.0fs)", len(baseline_val), len(txt_norm), window_sec)
            start_ts = time.monotonic()
            deadline = start_ts + max(3.0, float(window_sec))
            hard_cap = start_ts + max(15.0, float(window_sec) + 15.0)
            last_seen = baseline_val
            best_edited = ""
            changed_at = 0.0

            while time.monotonic() < deadline:
                with self._lock:
                    if self._gen != my_gen:
                        if best_edited:
                            self._process_diff(txt_norm, best_edited, baseline_full_text=baseline_val)
                        return
                time.sleep(0.20)
                cur_val = _read_element_value_macos(elem)
                if cur_val is None or cur_val == last_seen:
                    # Electron/Lexical 手改常重建内部节点，若句柄读空或无变化则动态重取焦点容器兜底
                    fresh_val, fresh_elem = read_focused_text_macos()
                    if fresh_elem is not None and fresh_val is not None:
                        cur_val = _normalize_ax_text(fresh_val)
                        elem = fresh_elem
                else:
                    cur_val = _normalize_ax_text(cur_val)

                if cur_val is None:
                    if best_edited:
                        self._process_diff(txt_norm, best_edited, baseline_full_text=baseline_val)
                    return
                if cur_val != last_seen:
                    if not cur_val.strip() and best_edited:
                        self._process_diff(txt_norm, best_edited, baseline_full_text=baseline_val)
                        return
                    last_seen = cur_val
                    changed_at = time.monotonic()
                    deadline = min(hard_cap, max(deadline, changed_at + 10.0))
                    if cur_val != baseline_val and extract_edit_pairs(txt_norm, cur_val, baseline_full_text=baseline_val):
                        best_edited = cur_val
                    continue
                # 内容已发生变化且连续稳定 >= 1.4s，说明用户已改完这个词
                if best_edited and changed_at > 0.0 and (time.monotonic() - changed_at) >= 1.4:
                    self._process_diff(txt_norm, best_edited, baseline_full_text=baseline_val)
                    return

            if best_edited:
                self._process_diff(txt_norm, best_edited, baseline_full_text=baseline_val)

        threading.Thread(target=_worker, daemon=True).start()

    def _process_diff(self, inserted_text: str, after_val: str, *, baseline_full_text: str = "") -> None:
        pairs = extract_edit_pairs(inserted_text, after_val, baseline_full_text=baseline_full_text)
        for wrong, right in pairs:
            dec, cw, cr = self._store.observe_pair(wrong, right, source="manual_edit")
            log.info("🧠 手改捕捉判定: %s → %s => %s", cw or wrong, cr or right, dec)
            if dec == "auto" and self._on_learned is not None:
                try:
                    self._on_learned(cw, cr)
                except Exception:
                    pass


default_store = LearnedCorrectionsStore()
