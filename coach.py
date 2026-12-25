"""写作教练核心：一次分析 = 综合诊断 + 情感 + 语法纠错与知识点 + 三档润色 + 深度词汇卡 + 巩固练习。

模型走智谱 GLM 的 OpenAI 兼容接口（免费模型 glm-4-flash-250414），密钥在 data/config.json。
四组请求并行，尽量把总等待时间压到最慢那组。
"""
from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CONFIG_FILE = ROOT / "data" / "config.json"


def _load_config() -> dict:
    cfg = {}
    if CONFIG_FILE.exists():
        try:
            cfg = json.loads(CONFIG_FILE.read_text(encoding="utf-8")) or {}
        except Exception:
            cfg = {}
    if os.environ.get("GLM_API_KEY"):
        cfg["api_key"] = os.environ["GLM_API_KEY"]
    return cfg


CFG = _load_config()
BASE = str(CFG.get("base_url") or "https://open.bigmodel.cn/api/paas/v4").rstrip("/")
KEY = str(CFG.get("api_key") or "")
MODEL = str(CFG.get("model") or "glm-4-flash-250414")
FALLBACK_MODELS = [str(m) for m in (CFG.get("fallback_models") or []) if m]

_op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
MAX_INPUT = 1200


def health() -> dict:
    return {
        "ok": bool(KEY),
        "configured": bool(KEY),
        "provider": str(CFG.get("provider") or "glm"),
        "model": MODEL,
    }


# ------------------------------------------------------------------ 模型调用


def _payload(model: str, system: str, user: str, max_tokens: int, temperature: float) -> dict:
    return {
        "model": model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "temperature": temperature,
        "max_tokens": max(64, int(max_tokens)),
        "response_format": {"type": "json_object"},
    }


def _chat(system: str, user: str, max_tokens: int = 900, temperature: float = 0.2) -> str:
    if not KEY:
        raise RuntimeError("还没有配置 API Key，请先填好 data/config.json")
    last = "未知错误"
    for model in [MODEL] + [m for m in FALLBACK_MODELS if m != MODEL]:
        for _ in range(2):
            try:
                req = urllib.request.Request(
                    f"{BASE}/chat/completions",
                    data=json.dumps(_payload(model, system, user, max_tokens, temperature)).encode("utf-8"),
                    headers={
                        "Authorization": "Bearer " + KEY,
                        "Content-Type": "application/json",
                    },
                )
                with _op.open(req, timeout=110) as r:
                    obj = json.loads(r.read().decode("utf-8"))
                msg = (obj.get("choices") or [{}])[0].get("message") or {}
                content = (msg.get("content") or "").strip()
                if content:
                    return content
                last = "模型返回了空内容"
            except urllib.error.HTTPError as e:
                detail = ""
                try:
                    detail = e.read().decode("utf-8", "replace")[:160]
                except Exception:
                    pass
                last = f"HTTP {e.code} {detail}".strip()
                if e.code in (400, 408, 409, 425, 429, 500, 502, 503, 504):
                    time.sleep(0.8)
                    continue
                break
            except Exception as e:
                last = f"{type(e).__name__}: {e}"
                time.sleep(0.6)
    raise RuntimeError(f"模型调用失败：{last}")


def _parse_json(raw: str) -> dict | None:
    raw = (raw or "").strip()
    if not raw:
        return None
    raw = re.sub(r"^```(?:json)?\s*", "", raw)
    raw = re.sub(r"\s*```$", "", raw)
    try:
        obj = json.loads(raw)
        return obj if isinstance(obj, dict) else None
    except Exception:
        m = re.search(r"\{.*\}", raw, re.S)
        if m:
            try:
                obj = json.loads(m.group(0))
                return obj if isinstance(obj, dict) else None
            except Exception:
                return None
    return None


def _extract(system: str, user: str, max_tokens: int, temperature: float = 0.2) -> dict:
    raw = _chat(system, user, max_tokens=max_tokens, temperature=temperature)
    return _parse_json(raw) or {}


# ------------------------------------------------------------------ 提示词

OVERVIEW_SYS = """你是一名专业的英语写作评估教练，熟悉雅思写作评分、CEFR 分级和学术写作规范。用户会输入一个英文句子或短段落（也可能是中文）。请只输出一个 JSON 对象，不要 markdown 代码块，不要任何解释。

JSON 结构：
{
  "overall": {
    "score": 0到100的整数,
    "cefr": "A2|B1|B2|C1",
    "verdict": "一句中文总评，不超过45字，点出最大优点和一个最该改的地方",
    "scores": {"grammar": 1到10的整数, "vocab": 1到10的整数, "structure": 1到10的整数, "naturalness": 1到10的整数}
  },
  "sentiment": {
    "label": "正面|中性|负面",
    "intensity": 1到5的整数,
    "tones": ["1到3个中文语气词"],
    "attitude": "主观|客观",
    "comment": "一句中文解读，不超过45字，说明情绪或态度是从原文哪些词看出来的",
    "cues": ["原文中体现情绪或态度的词，1到4个"]
  },
  "style": {
    "register": "口语|通用|正式|学术",
    "sentence_type": "简单句|并列句|复合句|并列复合句",
    "highlights": ["1到3条中文亮点，每条不超过22字"],
    "weaknesses": ["1到3条中文可提升点，每条不超过22字"]
  }
}

规则：
- 分数要诚实拉开差距：有语法错误的句子 grammar 最多 6 分、overall 最多 75；句式单一但正确的句子 structure 中等；用词基础平淡的 vocab 给 5 到 7 分；不要一律给高分或中间分。
- scores 四个维度：grammar 语法、vocab 词汇、structure 句式结构、naturalness 地道自然。
- cefr 按句子实际水平估：A2 基础、B1 中档、B2 较好、C1 高阶；有低级语法错误最高 B1。
- highlights 和 weaknesses 必须针对这个句子，具体到词或结构，不要写空话套话。
- sentiment 要诚实：陈述句可以是中性，不要硬贴情绪；情绪要靠原文线索支撑；cues 必须是原句里出现或直接体现的词。
- 除英文词句本身外，所有解释用简体中文。"""

LANGUAGE_SYS = """你是一名英语写作教练，专长语法纠错、语法点讲解和句子润色。用户输入英文句子或短段落（也可能中文）。请只输出一个 JSON 对象，不要 markdown 代码块，不要任何解释。

JSON 结构：
{
  "errors": [
    {"wrong": "原句里的最小错误片段", "fix": "改正后的同一片段",
     "type": "时态|主谓一致|冠词|介词|拼写|搭配|语序|标点|连词|其他",
     "why": "一句中文原因，不超过40字",
     "rule": "语法点名称，不超过16字，如 although 与 but 不连用",
     "knowledge": "把这个语法点讲清楚的中文讲解，不超过70字，含容易再犯的提醒",
     "example": "一个简短的英文正确例句，不超过14词"}
  ],
  "corrected_text": "只修正所有语法错误后的完整句子（保留原句用词和句式）",
  "versions": [
    {"tier": "natural", "label": "地道表达", "text": "在纠错版基础上重新措辞的地道英文句子", "note": "一句中文说明改了哪几处，不超过35字"},
    {"tier": "advanced", "label": "高分进阶", "text": "在地道表达基础上再升一档的英文句子，句式或用词明显更强", "note": "一句中文说明升级了什么，不超过35字"}
  ],
  "upgrades": [{"from": "原表达", "to": "升级表达", "why": "一句中文，不超过28字"}],
  "words": [
    {"word": "润色后新出现的单词或短语（必须出现在地道表达或高分进阶里，原句已有的词不收）",
     "from_original": "原句里对应的基础说法；没有对应就写空字符串",
     "syllables": "音节划分，如 al-though、con-grat-u-la-tions；简单词或短语留空字符串",
     "pos": "n. / v. / adj. / adv. / phr. / prep. / conj. 等",
     "level": "基础|CET4|CET6|考研|雅思|托福",
     "meaning": "常用中文释义1到2个，不超过20字",
     "root": "词根词缀或构词拆解，不超过30字；没把握就空字符串",
     "collocations": ["常见搭配", "常见搭配"],
     "example": "简短自然的英文例句，不超过14词，语境贴近原句",
     "synonyms": ["近义词或易混词"],
     "tip": "记忆或用法提醒，不超过30字"}
  ]
}

规则：
- errors 只列真实错误（语法、拼写、标点、搭配、语序、连词）。句子正确时 errors 必须是空数组 []，不要凑数，也不要把风格偏好或口语省略当错。
- 必须逐个检查常见错误：although/though 与 but 不能连用；because 与 so 不能连用；主谓一致；时态与不规则动词过去式、过去分词；冠词；介词搭配；可数不可数；比较级；否定句式；标点与大小写。
- 凡是 corrected_text 里改掉的地方，errors 里都必须有对应条目；例如句中有 "Although ..., but ..."，corrected_text 删掉了 but，errors 就必须有一条连词错误。不能只改 corrected_text 而不列出错误。
- 同一处错误只列一条；wrong 和 fix 是能对应的一小段，不要写整句；一处错误要改彻底。
- 每条错误都要给出 rule、knowledge、example：knowledge 要讲清规则本身和易错提醒，不要只重复 why。
- 语言必须与输入一致：输入是英文，corrected_text、versions 的 text 和 words 的英文都必须保持英文，绝对不能翻译成中文；输入是中文才用中文。
- 三个版本必须层层递进、肉眼可见地不同，绝对禁止复制：
  1) corrected_text 只修语法，保留原句用词和句式；
  2) 地道表达 natural 必须重新措辞，至少改 2 处平淡、生硬或中式表达（换更自然准确的动词、搭配、连接词，或压缩从句），不能和 corrected_text 相同或只差一个词；
  3) 高分进阶 advanced 必须在地道表达基础上再升一档，至少 2 处明显改动：改变句式（分词、让步倒装、名词化、合并或拆分句子）或换更精准有力的动词短语，达到演讲或雅思 7 分以上的表达水平，但不能堆砌生僻大词，不能改变原意或添加原文没有的事实。
  检验：把 corrected_text、地道表达、高分进阶三句并排读，必须一眼看出三档差别；只要有两档几乎一样（相同或只换了一个词），就是不合格，必须重写。
  参照示例（只学差距，不要照搬）：
  原句：Although he was very tired, but he still keeped working on his report until midnight.
  纠错版：Although he was very tired, he still kept working on his report until midnight.
  地道表达：Exhausted as he was, he kept working on his report until midnight.
  高分进阶：Despite his exhaustion, he pressed on with his report until midnight.
- upgrades 给 2 到 4 条真正有提升的词汇或句式替换（不要重复语法纠错），要能对应地道表达或高分进阶里的实际改动；from 和 to 各不超过 6 个词。
- words 给 6 到 8 个（最少也要 5 个），只收地道表达和高分进阶两档里新出现的词或短语：把两档中新换上的动词、形容词、名词、连接词和可套用的短语都收进来（如 Despite his fatigue 收 Despite、fatigue；persisted in working 收 persisted in working；ahead of schedule 收 ahead of schedule）。原句已有的词不收，只是语法纠错改对的词（如 keeped 改成 kept）也不算新词。
- upgrades 里每一条 to 中的核心新词或新短语都必须出现在 words 里；两档润色里每处明显改写至少收一条，并尽量搭配 1 个可直接套用的短语卡（例如 exhausted → be exhausted from、persisted in → persist in doing）。
- 如果两档润色改动较少，就把新换上的词、它所在的短语和常用搭配拆开收（如 Despite his fatigue 可收 Despite、fatigue、Despite his fatigue 三个条目中的至少两个），至少给 5 个，不要拿原句的词或编造的词凑数。
- words 每条给 from_original 对照原句基础说法；example 必须是英文例句且用法正确；collocations 给 1 到 3 个，synonyms 给 0 到 2 个；syllables 拿不准就留空字符串。
- 除英文词句本身外，所有解释用简体中文。"""

WORDS_SYS = """你是一名专业英语词汇教练，熟悉四六级、考研和雅思词汇分级。用户会给你【原句】和润色后的版本（纠错版、地道表达、高分进阶）。请从润色后的版本里挑出 6 到 8 个最值得学的新词或表达——重点收录润色中新出现、替换了原句基础词或平铺表达的单词和短语（例如原句 very tired 在润色里变成 exhausted / worn out，就收 exhausted、worn out；原句 keep working 变成 persisted in working，就收 persist in）。只输出一个 JSON 对象，不要 markdown 代码块。

JSON 结构：
{"words": [
  {"word": "单词或短语的规范写法（必须出现在润色后的版本里）",
   "from_original": "原句里对应的基础说法；没有对应就写空字符串",
   "syllables": "音节划分，如 al-though、con-grat-u-la-tions；简单词或短语可留空字符串",
   "pos": "n. / v. / adj. / adv. / phr. / prep. / conj. 等",
   "level": "基础|CET4|CET6|考研|雅思|托福",
   "meaning": "常用中文释义1到2个，不超过20字",
   "root": "词根词缀或构词拆解，不超过30字；没把握就空字符串",
   "collocations": ["常见搭配", "常见搭配"],
   "example": "简短自然的英文例句，不超过14词，语境贴近原句",
   "synonyms": ["近义词或易混词"],
   "tip": "记忆或用法提醒，不超过30字"}
]}

规则：
- word 必须出现在润色后的版本（地道表达、高分进阶或纠错版）里，优先收高分进阶里替换原句基础词的表达；不要只从原句里捡基础词。
- 不要收原句里已经原样出现的词；只收润色后新增或换掉原句基础说法的词与短语。
- 尽量给出 from_original（原句的基础说法，如原句用 very tired，word 是 exhausted，则 from_original 写 very tired），让人看出这次「升级了什么」；确实没有对应关系就留空字符串。
- example 必须是英文例句（不能写成中文翻译句），且该词用法必须正确；如果原句是中文，也给英文例句。
- collocations 给 1 到 3 个常用搭配（如 heavy rain、persist in doing、until midnight）；synonyms 给 0 到 2 个近义或易混表达。
- syllables 按音节用连字符拆开；拿不准或短语就留空字符串 ""。
- 只从高分进阶版本里挑新表达：给 4 到 8 个，改动少时给 2 到 3 个真正的新表达加 1 到 2 个文中出现的搭配短语即可，不要用原句已有的词凑数。
- 所有解释用简体中文（除英文词句本身）。"""

QUIZ_SYS = """你是一名英语老师，要根据用户输入的句子出 3 道巩固练习。请只输出一个 JSON 对象，不要 markdown 代码块。

JSON 结构：
{"quiz": [
  {"point": "考查点，不超过12字，如 although 用法、keep 的过去式",
   "question": "英文题干，可含 ____ 挖空，不超过22词",
   "options": ["选项1", "选项2", "选项3", "选项4"],
   "answer": 0到3的整数，表示正确选项在 options 中的下标,
   "explanation": "一句中文解析，不超过45字，说明为什么对、为什么错"}
]}

规则：
- 必须恰好出 3 道题，每题必须恰好 4 个选项，只有 1 个正确。不要出 True/False 题、判断题或只有两个选项的题。
- 3 道题必须紧扣原句里的语法风险、错误点或值得学的词汇用法；原句全对时，考同义替换、句式转换或句中词汇的搭配。
- 干扰项要像真实的易错答案；options 里不要加 A/B/C/D 前缀；每题选项之间不能重复。
- 题目用英文出，解析用中文。
- answer 必须是 0 到 3 的整数，且必须真正等于正确选项的下标。"""


# ------------------------------------------------------------------ 清洗工具


def _s(v, n=200) -> str:
    return re.sub(r"\s+", " ", str(v if v is not None else "")).strip()[:n]


def _clamp_int(v, lo, hi, default) -> int:
    try:
        return max(lo, min(hi, int(round(float(v)))))
    except Exception:
        return default


def _tokens(s: str) -> set[str]:
    return set(re.findall(r"[a-z']+", str(s or "").lower()))


def _str_list(v, n: int, maxlen: int) -> list[str]:
    items = v if isinstance(v, list) else []
    out = []
    for it in items:
        s = _s(it, maxlen)
        if s and s not in out:
            out.append(s)
        if len(out) >= n:
            break
    return out


def _mostly_english(text: str) -> bool:
    letters = len(re.findall(r"[A-Za-z]", text or ""))
    cjk = len(re.findall(r"[\u4e00-\u9fff]", text or ""))
    return letters >= 6 and letters > cjk * 2


def _cjk_heavy(s: str) -> bool:
    letters = len(re.findall(r"[A-Za-z]", s or ""))
    cjk = len(re.findall(r"[\u4e00-\u9fff]", s or ""))
    return cjk >= 4 and cjk * 2 > letters


def _clean_overall(v) -> dict:
    d = v if isinstance(v, dict) else {}
    sc = d.get("scores") if isinstance(d.get("scores"), dict) else {}
    cefr = _s(d.get("cefr"), 4).upper()
    if cefr not in ("A1", "A2", "B1", "B2", "C1"):
        cefr = ""
    return {
        "score": _clamp_int(d.get("score"), 0, 100, 60),
        "cefr": cefr,
        "verdict": _s(d.get("verdict"), 120),
        "scores": {
            "grammar": _clamp_int(sc.get("grammar"), 1, 10, 6),
            "vocab": _clamp_int(sc.get("vocab"), 1, 10, 6),
            "structure": _clamp_int(sc.get("structure"), 1, 10, 6),
            "naturalness": _clamp_int(sc.get("naturalness"), 1, 10, 6),
        },
    }


def _clean_tones(v) -> list[str]:
    bad = {"嗯", "哦", "啊", "呃", "哎", "哈", "呵"}
    tones = v if isinstance(v, list) else []
    out = []
    for t in tones:
        s = _s(t, 8)
        if len(s) < 2 or s in bad:
            continue
        if s not in out:
            out.append(s)
        if len(out) >= 3:
            break
    return out


def _clean_sentiment(v) -> dict:
    d = v if isinstance(v, dict) else {}
    label = _s(d.get("label"), 4)
    if label not in ("正面", "中性", "负面"):
        if any(k in label for k in ("正", "积极", "pos")):
            label = "正面"
        elif any(k in label for k in ("负", "消极", "neg")):
            label = "负面"
        else:
            label = "中性"
    attitude = _s(d.get("attitude"), 4)
    if attitude not in ("主观", "客观"):
        attitude = ""
    return {
        "label": label,
        "intensity": _clamp_int(d.get("intensity"), 1, 5, 3 if label != "中性" else 2),
        "tones": _clean_tones(d.get("tones")),
        "attitude": attitude,
        "comment": _s(d.get("comment"), 120),
        "cues": _str_list(d.get("cues"), 4, 30),
    }


def _clean_style(v) -> dict:
    d = v if isinstance(v, dict) else {}
    register = _s(d.get("register"), 6)
    if register not in ("口语", "通用", "正式", "学术"):
        register = "通用"
    stype = _s(d.get("sentence_type"), 8)
    if stype not in ("简单句", "并列句", "复合句", "并列复合句"):
        stype = ""
    return {
        "register": register,
        "sentence_type": stype,
        "highlights": _str_list(d.get("highlights"), 3, 60),
        "weaknesses": _str_list(d.get("weaknesses"), 3, 60),
    }


def _clean_errors(v) -> list[dict]:
    items = v if isinstance(v, list) else []
    out = []
    for it in items:
        if not isinstance(it, dict):
            continue
        wrong = _s(it.get("wrong"), 110)
        fix = _s(it.get("fix"), 150)
        if not wrong or not fix:
            continue
        out.append({
            "wrong": wrong,
            "fix": fix,
            "type": _s(it.get("type"), 12) or "其他",
            "why": _s(it.get("why"), 110),
            "rule": _s(it.get("rule"), 30),
            "knowledge": _s(it.get("knowledge"), 140),
            "example": _s(it.get("example"), 140),
        })
        if len(out) >= 10:
            break
    # 去掉被更长条目完全覆盖的重复项（如长片段订正里已含 keeped）
    keep = []
    for i, a in enumerate(out):
        a_w, a_f = a["wrong"].lower(), a["fix"].lower()
        covered = False
        for j, b in enumerate(out):
            if i == j:
                continue
            b_w, b_f = b["wrong"].lower(), b["fix"].lower()
            if len(b_w) > len(a_w) and a_w in b_w and a_f in b_f:
                covered = True
                break
        if not covered:
            keep.append(a)
    return keep


def _add_common_errors(text: str, errors: list[dict]) -> list[dict]:
    """模型偶尔只改 corrected_text 不把常见连词错误写进 errors：这里做规则兜底。"""
    out = list(errors)
    checks = [
        (
            r"\b(although|though)\b[^.;!?]*?,\s*but\b", "连词", "although 与 but 不连用", "but", "although",
            lambda p: re.sub(r",?\s*but$", "", p, flags=re.I).rstrip(", "),
            "although / though 已经引导让步状语从句，主句前不能再加 but；两个连接词只能留一个（句首 although，句中 but）。",
            "Although it rained, we went out. / It rained, but we went out.",
        ),
        (
            r"\b(because)\b[^.;!?]*?,\s*so\b", "连词", "because 与 so 不连用", "so", "because",
            lambda p: re.sub(r",?\s*so$", "", p, flags=re.I).rstrip(", "),
            "because 表原因、so 表结果，中文习惯「因为…所以…」，英文里两者不能同时出现在一个句子里。",
            "Because it rained, we stayed in. / It rained, so we stayed in.",
        ),
    ]
    for pat, typ, rule, join_word, lead_word, make_fix, knowledge, example in checks:
        m = re.search(pat, text, re.I)
        if not m:
            continue
        already = False
        for e in out:
            blob = " ".join([e.get("wrong", ""), e.get("rule", ""), e.get("why", "")]).lower()
            if join_word in blob and (lead_word in blob or "连词" in e.get("type", "")):
                already = True
                break
        if already:
            continue
        phrase = m.group(0).strip()
        out.insert(0, {
            "wrong": phrase,
            "fix": make_fix(phrase),
            "type": typ,
            "why": f"{rule}：去掉 {join_word}",
            "rule": rule,
            "knowledge": knowledge,
            "example": example,
        })
    return out


def _spelling_map(errors: list[dict]) -> tuple[dict[str, str], set[str]]:
    mapping: dict[str, str] = {}
    banned: set[str] = set()
    for g in errors:
        miss = _tokens(g.get("wrong", "")) - _tokens(g.get("fix", ""))
        added = _tokens(g.get("fix", "")) - _tokens(g.get("wrong", ""))
        banned |= miss
        if len(miss) == 1 and len(added) == 1:
            bad = next(iter(miss))
            good = next(iter(added))
            if len(bad) >= 3 and len(good) >= 2:
                mapping[bad] = good
    return mapping, banned


def _clean_language(v, input_text: str) -> dict:
    d = v if isinstance(v, dict) else {}
    errors = _clean_errors(d.get("errors"))
    corrected = _s(d.get("corrected_text"), 1400)
    raw_versions = d.get("versions") if isinstance(d.get("versions"), list) else []
    by_tier: dict[str, dict] = {}
    for it in raw_versions:
        if not isinstance(it, dict):
            continue
        tier = _s(it.get("tier"), 12).lower()
        text = _s(it.get("text"), 1400)
        if not text:
            continue
        label = _s(it.get("label"), 12) or ("地道表达" if tier == "natural" else "高分进阶")
        by_tier[tier if tier in ("natural", "advanced") else "natural"] = {
            "tier": tier if tier in ("natural", "advanced") else "natural",
            "label": label,
            "text": text,
            "note": _s(it.get("note"), 80),
        }
    if not corrected:
        corrected = input_text
    natural = by_tier.get("natural") or {"tier": "natural", "label": "地道表达", "text": corrected, "note": ""}
    advanced = by_tier.get("advanced") or {
        "tier": "advanced", "label": "高分进阶",
        "text": natural["text"], "note": "",
    }

    ups = []
    wrongs = [g["wrong"].lower() for g in errors]
    pairs = [(_tokens(g.get("wrong", "")), _tokens(g.get("fix", ""))) for g in errors]
    for it in (d.get("upgrades") if isinstance(d.get("upgrades"), list) else []):
        if not isinstance(it, dict):
            continue
        a, b = _s(it.get("from"), 80), _s(it.get("to"), 120)
        if not a or not b:
            continue
        f = a.lower()
        if any(w and (w in f or f in w) for w in wrongs):
            continue
        ft, tt = _tokens(a), _tokens(b)
        repeated = False
        for wt, xt in pairs:
            if len(wt & ft) >= 2 and len(xt & tt) >= 2:
                repeated = True
                break
        if repeated:
            continue
        ups.append({"from": a, "to": b, "why": _s(it.get("why"), 100)})
        if len(ups) >= 4:
            break

    return {
        "errors": errors,
        "corrected_text": corrected,
        "versions": [natural, advanced],
        "upgrades": ups,
    }


BASIC_SKIP = {
    "very", "good", "bad", "big", "small", "nice", "thing", "things", "people",
    "because", "although", "though", "but", "and", "so", "the", "a", "an",
    "is", "am", "are", "was", "were", "be", "been", "to", "of", "in", "on",
    "at", "for", "with", "this", "that", "it", "he", "she", "they", "we", "i",
}


def _clean_words(v, errors: list[dict], source_texts: list[str] | None = None, origin_text: str = "") -> list[dict]:
    items = v if isinstance(v, list) else []
    mapping, banned = _spelling_map(errors)
    fixed_forms = set(mapping.values())
    corpus = " ".join(x for x in (source_texts or []) if x).lower()
    origin = re.sub(r"\s+", " ", str(origin_text or "").lower()).strip()
    out, seen = [], set()
    for it in items:
        if not isinstance(it, dict):
            continue
        word = _s(it.get("word"), 60)
        if not word:
            continue
        example = _s(it.get("example"), 160)
        tip = _s(it.get("tip"), 100)
        low = word.lower()
        toks = _tokens(word)
        if low in mapping or (len(toks) == 1 and low in fixed_forms):
            continue  # 只改了拼写的原句词不算润色新词
        if low in banned or (len(toks) == 1 and (toks & banned)):
            continue
        if low in BASIC_SKIP:
            continue
        if word.lower() in seen:
            continue
        meaning = _s(it.get("meaning"), 70)
        if not meaning:
            continue
        if example and _cjk_heavy(example):
            example = ""  # 例句被写成中文翻译时不要，宁缺毋滥
        syl = _s(it.get("syllables"), 40)
        if syl and re.sub(r"[^a-z]", "", syl.lower()) != re.sub(r"[^a-z]", "", word.lower()):
            syl = ""  # 音节划分跟单词拼不出同一个词就丢掉，防止瞎编
        if corpus:
            # 只收润色后版本里真正出现、且原句里没有的新词/短语
            if len(toks) <= 1:
                found = re.search(r"\b" + re.escape(low) + r"\b", corpus) is not None
            else:
                found = low in corpus
            if not found:
                continue
            if origin:
                if len(toks) <= 1:
                    if re.search(r"\b" + re.escape(low) + r"\b", origin):
                        continue
                elif low in origin:
                    continue
        seen.add(word.lower())
        level = _s(it.get("level"), 8)
        if level not in ("基础", "CET4", "CET6", "考研", "雅思", "托福"):
            level = ""
        out.append({
            "word": word,
            "from_original": _s(it.get("from_original"), 60),
            "syllables": syl,
            "pos": _s(it.get("pos"), 16),
            "level": level,
            "meaning": meaning,
            "root": _s(it.get("root"), 60),
            "collocations": _str_list(it.get("collocations"), 3, 40),
            "example": example,
            "synonyms": _str_list(it.get("synonyms"), 2, 40),
            "tip": tip,
        })
        if len(out) >= 8:
            break
    return out


def _clean_quiz(v) -> list[dict]:
    items = v if isinstance(v, list) else []
    out = []
    for it in items:
        if not isinstance(it, dict):
            continue
        q = _s(it.get("question"), 200)
        opts = [_s(o, 90) for o in (it.get("options") if isinstance(it.get("options"), list) else []) if _s(o)]
        if not q or len(opts) != 4:
            continue
        try:
            ans = int(it.get("answer"))
        except Exception:
            continue
        if ans < 0 or ans > 3:
            continue
        out.append({
            "point": _s(it.get("point"), 24),
            "question": q,
            "options": opts,
            "answer": ans,
            "explanation": _s(it.get("explanation"), 120),
        })
        if len(out) >= 3:
            break
    return out


# ------------------------------------------------------------------ 四组并行请求


def _call_overview(text: str) -> dict:
    return _extract(OVERVIEW_SYS, f"请评估这个句子或段落：\n{text}", max_tokens=760, temperature=0.2)


def _call_language(text: str, reminder: str = "") -> dict:
    user = f"请纠错、讲解、润色并挑出润色后的新词：\n{text}"
    if reminder:
        user += f"\n\n注意：{reminder}"
    return _extract(LANGUAGE_SYS, user, max_tokens=3000, temperature=0.4)


def _call_words(text: str, lang: dict, reminder: str = "") -> dict:
    lines = [f"【原句】{text}", "", "【润色后的版本】"]
    if lang.get("corrected_text"):
        lines.append(f"纠错版：{lang['corrected_text']}")
    for v in lang.get("versions") or []:
        if v.get("text"):
            lines.append(f"{v.get('label') or '润色'}：{v['text']}")
    ups = lang.get("upgrades") or []
    if ups:
        lines.append("【升级要点】")
        for u in ups:
            lines.append(f"{u['from']} → {u['to']}")
    lines.append("请从润色后的版本里挑出最值得学的新词和升级表达（重点：润色中新出现或替换了原句基础词的表达）。")
    user = "\n".join(lines)
    if reminder:
        user += f"\n\n注意：{reminder}"
    return _extract(WORDS_SYS, user, max_tokens=1800, temperature=0.3)


def _polish_corpus(lang: dict) -> list[str]:
    """取地道表达与高分进阶两档润色（新词可以来自任意一档，原句已有的词仍会被过滤）。"""
    out = []
    for v in (lang.get("versions") or []):
        t = v.get("text", "")
        if t and t not in out:
            out.append(t)
    if not out and lang.get("corrected_text"):
        out = [lang["corrected_text"]]
    return out


def _call_quiz(text: str) -> dict:
    return _extract(QUIZ_SYS, f"请根据这个句子出 3 道巩固练习：\n{text}", max_tokens=850, temperature=0.35)


def _language_lang_wrong(text: str, lang: dict) -> bool:
    """英文输入却得到中文润色/中文 corrected_text 时判为不合格。"""
    if not _mostly_english(text):
        return False
    checks = [lang.get("corrected_text", "")] + [v.get("text", "") for v in lang.get("versions") or []]
    return any(_cjk_heavy(x) for x in checks if x)


def _flat_en(s: str) -> str:
    return re.sub(r"[^a-z0-9 ]+", " ", str(s or "").lower()).strip()


def _word_diff(a: str, b: str) -> int:
    """两个英文句子按词集合的差异词数（忽略重复与标点）。"""
    ta = set(_flat_en(a).split())
    tb = set(_flat_en(b).split())
    return len(ta ^ tb)


def _versions_too_same(lang: dict) -> bool:
    """三档润色几乎一样时返回 True（需要重写）。"""
    corr = lang.get("corrected_text", "")
    vs = lang.get("versions") or []
    nat = next((v.get("text", "") for v in vs if v.get("tier") == "natural"), "") or ""
    adv = next((v.get("text", "") for v in vs if v.get("tier") == "advanced"), "") or ""
    if not corr or not nat or not adv:
        return False
    if _flat_en(nat) == _flat_en(corr) or _flat_en(adv) == _flat_en(nat):
        return True
    if _word_diff(nat, corr) < 2 or _word_diff(adv, nat) < 2:
        return True
    return False


def analyze(text: str) -> dict:
    text = re.sub(r"\s+", " ", str(text or "")).strip()
    if not text:
        raise ValueError("请输入一个句子或一小段话")
    truncated = False
    if len(text) > MAX_INPUT:
        text = text[:MAX_INPUT]
        truncated = True

    fails: list[str] = []
    with ThreadPoolExecutor(max_workers=3) as pool:
        fa = pool.submit(_call_overview, text)
        fb = pool.submit(_call_language, text)
        fd = pool.submit(_call_quiz, text)

        raw_overview: dict = {}
        raw_language: dict = {}
        raw_quiz: dict = {}

        try:
            raw_overview = fa.result()
        except Exception as e:
            fails.append(f"总览诊断失败（{e}）")
        try:
            raw_language = fb.result()
        except Exception as e:
            fails.append(f"语法润色失败（{e}）")
        try:
            raw_quiz = fd.result()
        except Exception as e:
            fails.append(f"练习生成失败（{e}）")

    lang = _clean_language(raw_language, text)
    if raw_language and _language_lang_wrong(text, lang):
        # 模型把润色做成了翻译：带一句明确纠正再试一次
        try:
            raw_language = _call_language(
                text, reminder="原文是英文句子，corrected_text、versions 里的 text 和 words 里的英文都必须输出英文，绝对不能翻译成中文。"
            )
            lang = _clean_language(raw_language, text)
        except Exception as e:
            fails.append(f"润色重试失败（{e}）")

    if raw_language and not _language_lang_wrong(text, lang) and _versions_too_same(lang):
        # 三档润色几乎一模一样：带要求重写一次
        try:
            alt_raw = _call_language(
                text,
                reminder="三档润色现在几乎一模一样，不合格：地道表达必须重新措辞、至少改 2 处平淡或生硬的表达；高分进阶必须在地道表达基础上再改句式或用词至少 2 处；三句并排必须一眼看出差别。",
            )
            alt_lang = _clean_language(alt_raw, text)
            if not _language_lang_wrong(text, alt_lang):
                raw_language, lang = alt_raw, alt_lang
        except Exception:
            pass

    errors = _add_common_errors(text, lang["errors"])
    lang["errors"] = errors

    # 润色新词随润色请求一起返回（省掉一次串行模型调用）；缺失或太少时再单独补抽
    corpus = _polish_corpus(lang)
    words = _clean_words((raw_language or {}).get("words"), errors, corpus, text)
    if len(words) < 4:
        have0 = "、".join(w["word"] for w in words) or "无"
        try:
            extra = _clean_words((_call_words(
                text, lang,
                reminder=f"已有词卡：{have0}。请再补 3 到 4 个不同的新词或短语卡，必须出现在地道表达或高分进阶里、原句没有的词；不要和已有词重复。",
            ) or {}).get("words"), errors, corpus, text)
            have = {w["word"].lower() for w in words}
            for w in extra:
                if w["word"].lower() not in have:
                    words.append(w)
                    have.add(w["word"].lower())
                if len(words) >= 8:
                    break
        except Exception as e:
            fails.append(f"润色新词补抽失败（{e}）")

    # 模型漏写 from_original 时，用 upgrades 的替换对补齐
    for w in words:
        if w.get("from_original"):
            continue
        low = w["word"].lower()
        single = len(_tokens(w["word"])) <= 1
        for u in lang.get("upgrades") or []:
            frm = _s(u.get("from"), 80)
            to = _s(u.get("to"), 120).lower()
            if not frm or not to:
                continue
            hit = re.search(r"\b" + re.escape(low) + r"\b", to) is not None if single else (low in to)
            old = re.search(r"\b" + re.escape(low) + r"\b", frm.lower()) is not None if single else (low in frm.lower())
            if hit and not old:
                w["from_original"] = _s(frm, 60)
                break

    if not raw_overview and not raw_language and not raw_quiz:
        raise RuntimeError("模型没有返回任何结果：" + "；".join(fails))

    overview = _clean_overall((raw_overview or {}).get("overall"))
    sentiment = _clean_sentiment((raw_overview or {}).get("sentiment"))
    style = _clean_style((raw_overview or {}).get("style"))
    if raw_overview and not overview.get("verdict"):
        overview["verdict"] = "已完成语法与表达诊断，具体见下方各项。"
    quiz = _clean_quiz((raw_quiz or {}).get("quiz"))
    if raw_quiz and len(quiz) < 3:
        # 不足 3 道（常见原因：模型混进 True/False 或 2 选项题被筛掉）：带提醒重出一次
        try:
            quiz = _clean_quiz((_call_quiz(
                text + "\n\n（要求：必须恰好 3 道题，每题恰好 4 个英文选项，不要出 True/False 或判断题。）"
            ) or {}).get("quiz"))
        except Exception:
            pass

    return {
        "ok": True,
        "input": text,
        "truncated": truncated,
        "overall": overview,
        "sentiment": sentiment,
        "style": style,
        "errors": errors,
        "corrected_text": lang["corrected_text"],
        "versions": lang["versions"],
        "upgrades": lang["upgrades"],
        "words": words,
        "quiz": quiz,
        "warning": "；".join(fails) + "。其余结果已显示，可重试。" if fails else "",
    }


# ------------------------------------------------------------------ 互动：追问 / 改写练习 / 换风格


ASK_SYS = """你是英语写作教练。用户刚看完对一句英文的诊断（原句、语法纠错、地道表达、高分进阶、生词卡），现在向你追问。
请直接回答问题：解释语法或搭配、对比用词、给更多例句，或按他的要求再改一版。不要客套，不要说"好问题"。
只输出一个 JSON 对象，不要 markdown 代码块：{"answer": "中文讲解，英文例句保留英文，不超过 160 字，可分 2 到 3 点用换行分隔"}"""


def ask(context: dict, question: str, history: list | None = None) -> dict:
    question = _s(question, 400)
    if not question:
        raise ValueError("先输入你的问题")
    ctx = context if isinstance(context, dict) else {}
    lines = []
    if ctx.get("input"):
        lines.append(f"【原句】{ctx.get('input')}")
    if ctx.get("corrected_text"):
        lines.append(f"【纠错版】{ctx.get('corrected_text')}")
    for v in (ctx.get("versions") or []):
        if isinstance(v, dict) and v.get("text"):
            lines.append(f"【{v.get('label') or '润色'}】{v['text']}")
    errs = ctx.get("errors") or []
    if errs:
        lines.append("【语法点】" + "；".join(f"{_s(e.get('wrong'),40)} → {_s(e.get('fix'),40)}（{_s(e.get('rule'),30)}）" for e in errs[:4]))
    ws = ctx.get("words") or []
    if ws:
        lines.append("【生词】" + "、".join(f"{_s(w.get('word'),30)}（{_s(w.get('meaning'),20)}）" for w in ws[:8]))
    for h in (history or [])[-4:]:
        if isinstance(h, dict) and h.get("content"):
            who = "学生" if h.get("role") == "user" else "老师"
            h_text = _s(h.get("content"), 300)
            lines.append(f"{who}：{h_text}")
    lines.append(f"学生的问题：{question}")
    obj = _extract(ASK_SYS, "\n".join(lines), max_tokens=650, temperature=0.4)
    ans = _s(obj.get("answer"), 900)
    if not ans:
        raise RuntimeError("模型没有给出回答，请再试一次")
    return {"ok": True, "answer": ans}


REVISE_SYS = """你是英语写作教练，正在给学生的改写练习打分。用户会给你【原句】【参考润色】和【学生的改写】。
请对比参考润色，评价学生的改写。只输出一个 JSON 对象，不要 markdown 代码块：
{"score": 0到100的整数,
 "verdict": "一句中文总评，不超过40字",
 "strengths": ["1到2条中文优点，每条不超过24字"],
 "issues": [{"wrong": "学生句中的问题片段", "fix": "建议改法", "why": "一句中文原因，不超过35字"}],
 "improved": "在学生改写基础上润色出的最佳英文版本"}

规则：
- 学生句语法正确时 issues 可以是空数组 []，不要硬挑错；如果表达平淡，可以指出可提升的用词或句式。
- 评分要诚实：有明显语法错误最多 70 分；正确但平淡 70 到 84；接近或优于参考润色 85 到 100。
- improved 必须基于学生的句子改，不能整句换成参考答案；不能改变原意或添加原文没有的事实。
- 英文句子保持英文，解释用简体中文。"""


def revise(original: str, reference: str, student: str) -> dict:
    student = _s(student, 1200)
    if not student:
        raise ValueError("先写下你的改写")
    user = f"【原句】{original}\n【参考润色】{reference}\n【学生的改写】{student}"
    d = _extract(REVISE_SYS, user, max_tokens=900, temperature=0.3)
    score = _clamp_int(d.get("score"), 0, 100, 70)
    strengths = _str_list(d.get("strengths"), 3, 40)
    issues = []
    for it in (d.get("issues") if isinstance(d.get("issues"), list) else []):
        if not isinstance(it, dict):
            continue
        wrong, fix = _s(it.get("wrong"), 80), _s(it.get("fix"), 80)
        if not wrong or not fix:
            continue
        issues.append({"wrong": wrong, "fix": fix, "why": _s(it.get("why"), 80)})
        if len(issues) >= 4:
            break
    improved = _s(d.get("improved"), 1200)
    if not improved:
        improved = student
    return {
        "ok": True,
        "score": score,
        "verdict": _s(d.get("verdict"), 80) or "已完成点评。",
        "strengths": strengths,
        "issues": issues,
        "improved": improved,
    }


RESTYLE_SYS = """你是英语写作教练。把给定的英文句子改写成用户指定的风格版本（如学术写作、演讲、日常口语、雅思作文、商务邮件）。
只改风格和措辞，不改变原意、不添加原文没有的事实。只输出一个 JSON 对象，不要 markdown 代码块：
{"text": "改写后的英文句子", "note": "一句中文说明这版改了什么，不超过32字"}"""


def restyle(text: str, style: str) -> dict:
    text = _s(text, 1200)
    style = _s(style, 30) or "更正式"
    if not text:
        raise ValueError("缺少要改写的句子")
    user = f"请把下面这句英文改写成【{style}】风格：\n{text}"
    d = _extract(RESTYLE_SYS, user, max_tokens=600, temperature=0.45)
    out = _s(d.get("text"), 1200)
    if not out:
        raise RuntimeError("模型没有返回改写结果，请再试一次")
    if _mostly_english(text) and _cjk_heavy(out):
        raise RuntimeError("模型返回了中文，请再试一次")
    return {"ok": True, "style": style, "text": out, "note": _s(d.get("note"), 80)}


# ------------------------------------------------------------------ 语法课堂


GRAMMAR_LESSONS = [
    {
        "id": "agreement",
        "tag": "句子基础",
        "title": "主谓一致",
        "en": "Subject-Verb Agreement",
        "rule": "谓语动词的单复数跟着主语走，不跟着离它最近的名词走。",
        "points": [
            "主语是第三人称单数（he / she / it、单数名词、不可数名词）时，一般现在时动词加 -s / -es；其他人称用动词原形。",
            "主语后面跟 with / together with / as well as / along with 时，谓语仍跟前面的主语一致：The teacher, along with his students, is in the classroom.",
            "each / every / everyone / somebody / neither of / either of 作主语通常用单数；there be 句型看后面第一个名词：There is a book and two pens on the desk.",
        ],
        "mistakes": [
            {"wrong": "The number of students are increasing.", "right": "The number of students is increasing.", "why": "the number of 表示“……的数量”，作主语用单数；a number of 才表示“许多”，谓语用复数。"},
            {"wrong": "Everyone have their own opinion.", "right": "Everyone has their own opinion.", "why": "everyone 作主语时谓语用单数；后面的 their 在口语里可用来指代，但动词不能变复数。"},
        ],
        "examples": [
            {"en": "The list of items is on the desk.", "zh": "物品清单在桌子上。"},
            {"en": "Two hours is enough for the task.", "zh": "两个小时足够完成这项任务。"},
        ],
    },
    {
        "id": "tense",
        "tag": "时态",
        "title": "一般过去时 vs 现在完成时",
        "en": "Simple Past vs Present Perfect",
        "rule": "一般过去时说“过去发生、不强调对现在的影响”；现在完成时说“过去发生、对现在有影响”，不能和具体过去时间连用。",
        "points": [
            "有 yesterday / last week / in 2010 / two days ago 等明确过去时间时，只能用一般过去时。",
            "现在完成时用 have / has + 过去分词，常与 already / yet / ever / never / just / so far / since / for 连用。",
            "since 后接时间点（since 2020），for 后接时间段（for three years）。",
        ],
        "mistakes": [
            {"wrong": "I have seen him yesterday.", "right": "I saw him yesterday.", "why": "yesterday 是明确的过去时间，不能用现在完成时。"},
            {"wrong": "She has finished her homework two hours ago.", "right": "She finished her homework two hours ago.", "why": "…ago 表示具体过去时间，要用一般过去时。"},
        ],
        "examples": [
            {"en": "I finished the report last night.", "zh": "我昨晚完成了报告。"},
            {"en": "I have finished the report, so I can relax now.", "zh": "我已经写完报告了，现在可以放松了。"},
        ],
    },
    {
        "id": "irregular",
        "tag": "动词",
        "title": "不规则动词过去式与过去分词",
        "en": "Irregular Verbs",
        "rule": "不规则动词的过去式和过去分词必须逐个记准：过去式用于一般过去时，过去分词用于完成时和被动语态。",
        "points": [
            "高频三态：keep-kept-kept、write-wrote-written、choose-chose-chosen、begin-began-begun、go-went-gone、take-took-taken、break-broke-broken、teach-taught-taught。",
            "过去式用于一般过去时：He kept working until midnight. 过去分词用于 have/has done 或 be done：The window was broken.",
            "容易混的一组：lie（躺）lay lain；lay（放）laid laid；rise（升起）rose risen；raise（举起）raised raised。",
        ],
        "mistakes": [
            {"wrong": "He keeped working until midnight.", "right": "He kept working until midnight.", "why": "keep 是不规则动词，过去式是 kept，不是 keeped。"},
            {"wrong": "The window was broke by the storm.", "right": "The window was broken by the storm.", "why": "被动语态 be + 过去分词，break 的过去分词是 broken。"},
        ],
        "examples": [
            {"en": "He kept working until midnight.", "zh": "他一直工作到午夜。"},
            {"en": "The window was broken by the storm.", "zh": "窗户被暴风雨打破了。"},
        ],
    },
    {
        "id": "articles",
        "tag": "限定词",
        "title": "冠词 a / an / the",
        "en": "Articles",
        "rule": "单数可数名词前通常需要冠词：泛指用 a / an，特指用 the；复数或不可数名词泛指时可不加冠词。",
        "points": [
            "a 用在辅音音素前，an 用在元音音素前，看发音不看字母：an hour、a university、an honest boy。",
            "第一次提到用 a / an，再次提到或双方都知道用 the。",
            "最高级、序数词、独一无二的事物前用 the：the best、the first、the sun；学科、球类、三餐前一般不加。",
        ],
        "mistakes": [
            {"wrong": "He is a honest man.", "right": "He is an honest man.", "why": "honest 的 h 不发音，开头是元音音素，所以用 an。"},
            {"wrong": "She is best student in our class.", "right": "She is the best student in our class.", "why": "形容词最高级前要用 the。"},
        ],
        "examples": [
            {"en": "It took me an hour to finish the task.", "zh": "完成这项任务花了我一个小时。"},
            {"en": "The book on the desk is mine.", "zh": "桌上的那本书是我的。"},
        ],
    },
    {
        "id": "preposition",
        "tag": "介词",
        "title": "介词与固定搭配",
        "en": "Prepositions & Collocations",
        "rule": "介词选择靠固定搭配记，不能按中文直译。",
        "points": [
            "常见搭配：depend on、insist on、be interested in、be good at、be afraid of、participate in、result in、contribute to、lead to、prevent ... from doing。",
            "时间：in + 年 / 月 / 季节，on + 具体某天，at + 时刻。",
            "地点：at 小地点，in 大地点：arrive at the station、arrive in Beijing。",
        ],
        "mistakes": [
            {"wrong": "It depends of you.", "right": "It depends on you.", "why": "depend 后面固定接 on。"},
            {"wrong": "He is good in English.", "right": "He is good at English.", "why": "be good at 表示“擅长”，是固定搭配。"},
        ],
        "examples": [
            {"en": "Success depends on hard work.", "zh": "成功取决于努力。"},
            {"en": "She is interested in Chinese history.", "zh": "她对中国历史感兴趣。"},
        ],
    },
    {
        "id": "countable",
        "tag": "名词",
        "title": "可数名词与不可数名词",
        "en": "Countable & Uncountable Nouns",
        "rule": "不可数名词没有复数，不能直接加 a / an，要用 a piece of、some、much 等修饰。",
        "points": [
            "常见不可数名词：advice、information、news、furniture、equipment、homework、progress、research、knowledge、weather。",
            "计量说法：a piece of advice、a piece of news、a lot of information。",
            "可数名词变复数才能表泛指：Books are important. 不可数名词直接用原形：Water is important.",
        ],
        "mistakes": [
            {"wrong": "He gave me a good advice.", "right": "He gave me some good advice.", "why": "advice 不可数，不能直接加 a；可用 some 或 a piece of。"},
            {"wrong": "I have many homeworks today.", "right": "I have a lot of homework today.", "why": "homework 不可数，没有复数形式。"},
        ],
        "examples": [
            {"en": "She gave me some useful advice.", "zh": "她给了我一些有用的建议。"},
            {"en": "The news is surprising.", "zh": "这个消息令人惊讶。"},
        ],
    },
    {
        "id": "comparison",
        "tag": "形容词副词",
        "title": "比较级与最高级",
        "en": "Comparatives & Superlatives",
        "rule": "两者比较用比较级 + than；三者及以上用 the + 最高级 + in / of 范围。",
        "points": [
            "短词加 -er / -est，多音节词用 more / most；不规则变化：good-better-best、bad-worse-worst、many/much-more-most、little-less-least。",
            "比较级前的程度修饰用 much / a lot / even / far，不能用 very：much taller，不是 very taller。",
            "“越来越……”用 more and more important；“越……越……”用 the more ..., the more ...。",
        ],
        "mistakes": [
            {"wrong": "He is more taller than me.", "right": "He is much taller than me.", "why": "taller 已经是比较级，不能再加 more；加强程度用 much。"},
            {"wrong": "This is the most best way.", "right": "This is the best way.", "why": "best 本身是最高级，不能再加 most。"},
        ],
        "examples": [
            {"en": "This book is more interesting than that one.", "zh": "这本书比那本更有趣。"},
            {"en": "He runs much faster than his brother.", "zh": "他跑得比他哥哥快得多。"},
        ],
    },
    {
        "id": "conjunction",
        "tag": "连词",
        "title": "although / but 与 because / so",
        "en": "Conjunctions",
        "rule": "although / though 和 but 不能同时用；because 和 so 不能同时用：一个句子只能有一个连接词表达同一层关系。",
        "points": [
            "Although he was tired, he kept working. = He was tired, but he kept working.",
            "Because it was raining, we stayed indoors. = It was raining, so we stayed indoors.",
            "though 可以放句末表示“不过”（口语）；although 更正式，通常放句首或句中。",
        ],
        "mistakes": [
            {"wrong": "Although he was tired, but he kept working.", "right": "Although he was tired, he kept working.", "why": "although 已经表让步，再加 but 就重复了，删掉 but。"},
            {"wrong": "Because it rained, so we stayed home.", "right": "Because it rained, we stayed home.", "why": "because 已经表原因，不能再和 so 连用。"},
        ],
        "examples": [
            {"en": "Although the task was hard, she finished it on time.", "zh": "尽管任务很难，她还是按时完成了。"},
            {"en": "Because the bus was late, we missed the meeting.", "zh": "因为公交车晚点，我们错过了会议。"},
        ],
    },
    {
        "id": "relative",
        "tag": "复合句",
        "title": "定语从句",
        "en": "Relative Clauses",
        "rule": "定语从句放在名词后，用 who（人）、which（物）、that（人或物）、where（地点）、when（时间）连接。",
        "points": [
            "关系代词在从句中作主语或宾语，作宾语时可以省略：The book (that) I bought is new.",
            "介词后指物只能用 which，指人用 whom：the city in which I grew up。",
            "先行词是物、从句用逗号隔开时（非限制性定语从句）用 which，不用 that；指人用 who。",
        ],
        "mistakes": [
            {"wrong": "This is the house where I visited last year.", "right": "This is the house that I visited last year.", "why": "visit 后面缺宾语，要用关系代词 that / which；where 只能在从句中作地点状语。"},
            {"wrong": "The man which lives next door is a doctor.", "right": "The man who lives next door is a doctor.", "why": "先行词是人时用 who，不用 which。"},
        ],
        "examples": [
            {"en": "The woman who teaches us English is from Canada.", "zh": "教我们英语的那位女士来自加拿大。"},
            {"en": "This is the city where I was born.", "zh": "这就是我出生的城市。"},
        ],
    },
    {
        "id": "nonfinite",
        "tag": "动词",
        "title": "非谓语动词",
        "en": "Infinitives & Gerunds",
        "rule": "一个句子只能有一个谓语；其他动词要用 to do（目的 / 将来）、doing（主动 / 进行）、done（被动 / 完成）。",
        "points": [
            "表目的用 to do：He got up early to catch the bus.",
            "主动进行或习惯用 doing：Reading helps me relax. / I enjoy reading.",
            "被动或完成用 done：Given more time, I could finish it. / The book written by Lu Xun is popular.",
            "常见接 doing 的动词：enjoy、finish、practice、mind、avoid、suggest、keep、consider；接 to do 的动词：want、decide、hope、plan、refuse、afford。",
        ],
        "mistakes": [
            {"wrong": "I enjoy read books.", "right": "I enjoy reading books.", "why": "enjoy 后面固定接动名词 doing。"},
            {"wrong": "He suggested to go earlier.", "right": "He suggested going earlier.", "why": "suggest 后面接 doing，不接 to do。"},
        ],
        "examples": [
            {"en": "She practices speaking English every day.", "zh": "她每天练习说英语。"},
            {"en": "Seen from the hill, the city looks beautiful.", "zh": "从山上看，这座城市很美。"},
        ],
    },
    {
        "id": "inversion",
        "tag": "特殊句式",
        "title": "倒装与强调句",
        "en": "Inversion & Cleft Sentences",
        "rule": "否定词放句首要部分倒装（助动词提到主语前）；强调句用 It is / was ... that / who ...。",
        "points": [
            "Never / Not only / Hardly / Seldom 等否定词放句首，主句要部分倒装：Never have I seen such a view.",
            "Only + 状语放句首也要倒装：Only in this way can we solve the problem.",
            "强调句结构：It is / was + 被强调部分 + that / who + 其余部分：It was yesterday that I met him.",
        ],
        "mistakes": [
            {"wrong": "Never I have seen such a beautiful view.", "right": "Never have I seen such a beautiful view.", "why": "否定词 never 放句首，助动词 have 要提到主语 I 前面。"},
            {"wrong": "It is the teacher who help me a lot.", "right": "It is the teacher who helps me a lot.", "why": "强调句去掉 It is ... that / who 后仍是完整句子；the teacher 是单数，动词要用 helps。"},
        ],
        "examples": [
            {"en": "Never have I felt so proud.", "zh": "我从未如此自豪。"},
            {"en": "It was her patience that changed my mind.", "zh": "正是她的耐心改变了我的想法。"},
        ],
    },
]


def grammar_topics() -> dict:
    return {"ok": True, "topics": GRAMMAR_LESSONS}


def _quiz_retry(prompt: str, extra: str = "") -> list[dict]:
    best: list[dict] = []
    for attempt in range(3):
        p = prompt
        if attempt > 0:
            p += "\n\n（要求：必须恰好 3 道题，每题恰好 4 个英文选项，不要出 True/False 或判断题。" + extra + "）"
        try:
            d = _extract(QUIZ_SYS, p, max_tokens=900, temperature=0.4 + 0.05 * attempt)
            quiz = _clean_quiz((d or {}).get("quiz"))
        except Exception:
            quiz = []
        if len(quiz) >= 3:
            return quiz
        if len(quiz) > len(best):
            best = quiz
    return best


def quiz_for_words(words) -> dict:
    ws = []
    for w in (words if isinstance(words, list) else []):
        s = _s(w, 40)
        if s and s not in ws:
            ws.append(s)
    if not ws:
        raise ValueError("生词库里还没有单词")
    prompt = "请根据下面这些单词出 3 道巩固练习（考词义、搭配或用法）：\n" + "、".join(ws[:14])
    return {"ok": True, "quiz": _quiz_retry(prompt)}


def quiz_for_topic(topic_id: str) -> dict:
    key = _s(topic_id, 60)
    lesson = next((x for x in GRAMMAR_LESSONS if x["id"] == key or x["title"] == key), None)
    if not lesson:
        raise ValueError("没有这个语法知识点")
    errs = "；".join(f"{m['wrong']} → {m['right']}" for m in lesson["mistakes"])
    prompt = (
        f"请根据这个语法点出 3 道巩固练习：\n语法点：{lesson['title']}（{lesson['en']}）\n"
        f"规则：{lesson['rule']}\n常见错误：{errs}"
    )
    return {"ok": True, "quiz": _quiz_retry(prompt)}
