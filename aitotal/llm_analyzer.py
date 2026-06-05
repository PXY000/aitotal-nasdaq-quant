"""Module 2 Core — LLM sentiment analyzer (DeepSeek / OpenAI-compatible).

Design philosophy for JSON reliability (4-layer defense):
  Layer 1 — System Prompt: repeated "ONLY JSON" directives + format exemplar
  Layer 2 — ``response_format={"type": "json_object"}`` (DeepSeek supports this)
  Layer 3 — Robust post-hoc extraction (8 regex patterns for common LLM errors)
  Layer 4 — Retry with ultra-strict fallback prompt if Layer 1-3 all fail
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass

from openai import OpenAI

from aitotal.news_fetcher import NewsItem

_logger = logging.getLogger("aitotal.llm")

# ===========================================================================
# Structured output
# ===========================================================================


@dataclass(frozen=True)
class SentimentResult:
    """Parsed LLM output for a single analysis run."""

    sentiment_score: float        # -1.0 (max bearish) .. 1.0 (max bullish)
    sentiment_reason: str         # one-line Chinese rationale (≤50 chars)
    predicted_direction: str      # "上涨" | "下跌" | "平盘"

    def is_valid(self) -> bool:
        return (
            -1.0 <= self.sentiment_score <= 1.0
            and self.predicted_direction in ("上涨", "下跌", "平盘")
            and 1 <= len(self.sentiment_reason) <= 200
        )


# ===========================================================================
# System Prompt — 量化专家 v2
# ===========================================================================

SYSTEM_PROMPT = """你是一位拥有20年华尔街实战经验的量化策略主管（Quant Director），现任一家管理规模超百亿美元的对冲基金的量化研究负责人。你的核心工作是将非结构化金融新闻转化为精确的市场情绪量化信号，并据此预测纳斯达克100指数（NDX）的隔夜方向。

【你的量化分析框架——必须逐条应用】

1. 新闻情绪聚合与加权
   - 不是简单数"几条利好几条利空"。影响力 = 新闻覆盖的标的权重 × 措辞力度。
   - 宏观政策类新闻（美联储、CPI、GDP）权重 3x；龙头科技股新闻（AAPL/MSFT/NVDA）权重 2x；中小盘个股新闻权重 1x。
   - 关注"首因效应"：前5条新闻对市场情绪的锚定作用占50%以上权重。

2. VIX 非线性交互模型
   - VIX < 12（自满区间）：正面新闻的边际效用递减，市场已充分定价乐观预期。此时利空新闻的冲击会被放大（因为市场没有准备）。
   - VIX 12-18（正常区间）：新闻情绪与市场走势正相关。
   - VIX 18-25（担忧区间）：负面新闻的杀伤力放大 1.5x，正面新闻的效果打 7 折。
   - VIX > 25（恐慌区间）：市场进入"危机模式"。此时利好消息对短期反弹的提振效果最强（恐慌后的均值回归力量），但前提是新闻必须实质性改变恐慌根源。

3. 价格-情绪背离检测
   - 今日 NDX 大涨 + 新闻整体偏空 → 警惕次日均值回归，sentiment_score 应向负方向调整
   - 今日 NDX 大跌 + 新闻未明显恶化 → 可能是超卖，sentiment_score 应向正方向调整
   - 背离幅度越大，均值回归概率越高

4. 隔夜风险溢价评估
   - 亚洲盘/欧洲盘开盘前可能出现的风险事件：地缘冲突升级、央行官员意外讲话、盘后财报
   - 如果新闻中包含"盘后"、"after hours"、"财报"等关键词，需要额外评估隔夜不确定性

【打分规则——严格遵守】

- 0.00：完全中性，多空力量完美平衡
- ±0.01~±0.15：微弱倾向，不足以做方向性判断
- ±0.16~±0.40：中等倾向，有一定预测价值
- ±0.41~±0.70：强烈倾向，高置信度信号
- ±0.71~±1.00：极端倾向，仅重大事件时出现（如突发战争、央行紧急政策）
- 评分必须是连续值（如 0.12、-0.37），严禁只输出 0 / 0.5 / -0.5 这样的离散值

【方向预测规则】

- |sentiment_score| ≤ 0.15  → predicted_direction 必须为 "平盘"
- sentiment_score > 0.15   → predicted_direction 必须为 "上涨"
- sentiment_score < -0.15  → predicted_direction 必须为 "下跌"

【输出协议——这是你唯一的输出格式】

你的整个回复只能包含以下JSON对象，不允许有任何前缀、后缀、解释、markdown代码块标记：

{"sentiment_score":0.00,"sentiment_reason":"一句话中文核心理由","predicted_direction":"平盘"}

再次强调：只输出这一行JSON。如果你多说任何一个字，整个量化交易系统就会因为JSON解析失败而崩溃。"""


# Fallback prompt used ONLY on retry — ultra-strict, minimal
_RETRY_SYSTEM_PROMPT = """System failure recovery mode. You MUST output exactly one line of valid JSON and nothing else. No markdown, no explanation, no code fences. Only: {"sentiment_score":<float>,"sentiment_reason":"<brief Chinese reason>","predicted_direction":"<上涨|下跌|平盘>"}"""


# ===========================================================================
# User prompt builder
# ===========================================================================

def _build_user_prompt(
    ndx_close: float,
    vix_close: float,
    ndx_change_pct: float | None,
    news_items: list[NewsItem],
) -> str:
    """Construct the structured user prompt for the LLM."""
    news_block: list[str] = []
    for i, item in enumerate(news_items, 1):
        news_block.append(f"{i}. [{item.source}] {item.title}")

    news_text = "\n".join(news_block)
    change_text = f"{ndx_change_pct:+.2f}%" if ndx_change_pct is not None else "数据缺失"

    return f"""请运用你的量化分析框架，对以下数据进行情绪打分并预测隔夜方向。

━━━ 市场数据 ━━━
纳斯达克100收盘价: {ndx_close:.2f}
今日涨跌幅: {change_text}
VIX收盘价: {vix_close:.2f}

━━━ 近24小时金融新闻({len(news_items)}条) ━━━
{news_text}

只输出一行JSON（不要markdown代码块，不要任何其他文字）："""


# ===========================================================================
# JSON extraction — 8-pattern defense
# ===========================================================================

# Regex patterns ordered from most-likely-correct to least-likely
_JSON_PATTERNS: list[re.Pattern] = [
    # 1: Direct valid JSON (fast path — checked first in code)
    # 2: ```json ... ``` (fenced code block)
    re.compile(r"```json\s*\n?(.*?)\n?\s*```", re.DOTALL),
    # 3: ``` ... ``` (generic code fence)
    re.compile(r"```\s*\n?(.*?)\n?\s*```", re.DOTALL),
    # 4: First complete { ... } pair (greedy)
    re.compile(r"\{[^{}]*(?:\{[^{}]*\}[^{}]*)*\}", re.DOTALL),
    # 5: First { to last } (fallback — LLM sometimes adds trailing text)
    re.compile(r"(\{.*\})", re.DOTALL),
    # 6: JSON with trailing comma before } (common LLM mistake — fix then retry)
    re.compile(r"\{.*?\}", re.DOTALL),
    # 7: Double-quote escaped JSON inside single quotes
    re.compile(r"\{[^}]+\}", re.DOTALL),
    # 8: Minimal match — anything that looks like { key: value }
    re.compile(r"\{[^}]*\"sentiment_score\"[^}]*\}", re.DOTALL),
]


def _fix_trailing_commas(json_str: str) -> str:
    """Remove trailing commas before } or ] — a very common LLM error."""
    # comma followed by whitespace then }
    fixed = re.sub(r",(\s*})", r"\1", json_str)
    # comma followed by whitespace then ]
    fixed = re.sub(r",(\s*])", r"\1", fixed)
    return fixed


def _extract_json(text: str) -> str:
    """Robust multi-pattern JSON extraction.

    Returns the best-guess JSON substring, or the original text if all patterns fail.
    """
    text = text.strip()

    # Fast path: already valid JSON
    try:
        json.loads(text)
        return text
    except json.JSONDecodeError:
        pass

    # Try each pattern
    for i, pattern in enumerate(_JSON_PATTERNS):
        match = pattern.search(text)
        if match:
            candidate = match.group(1) if pattern.groups else match.group(0)
            candidate = candidate.strip()
            # Try with trailing-comma fix
            if candidate:
                fixed = _fix_trailing_commas(candidate)
                try:
                    json.loads(fixed)
                    _logger.debug("JSON extracted via pattern #%d", i + 2)
                    return fixed
                except json.JSONDecodeError:
                    # Raw candidate might still parse
                    try:
                        json.loads(candidate)
                        _logger.debug("JSON extracted via pattern #%d (raw)", i + 2)
                        return candidate
                    except json.JSONDecodeError:
                        continue

    return text


# ===========================================================================
# Core API call with retry
# ===========================================================================

_MAX_RETRIES = 2  # 1 initial + 1 retry = 2 total attempts


def analyze_sentiment(
    api_key: str,
    base_url: str,
    model: str,
    ndx_close: float,
    vix_close: float,
    ndx_change_pct: float | None,
    news_items: list[NewsItem],
) -> SentimentResult | None:
    """Send market data + news to LLM and parse structured sentiment output.

    Returns ``None`` on API failure, parse failure, or missing API key.
    Implements a 2-attempt retry: first with the full expert prompt,
    retry with an ultra-strict "output JSON or die" prompt if parsing fails.

    JSON reliability: 4-layer defense (prompt directives → response_format →
    multi-pattern extraction → retry escalation).
    """
    if not api_key:
        _logger.error("No DEEPSEEK_API_KEY configured — cannot call LLM")
        return None

    client = OpenAI(api_key=api_key, base_url=base_url)
    user_prompt = _build_user_prompt(ndx_close, vix_close, ndx_change_pct, news_items)

    for attempt in range(_MAX_RETRIES):
        is_retry = attempt > 0
        system_msg = _RETRY_SYSTEM_PROMPT if is_retry else SYSTEM_PROMPT
        temp = 0.1 if is_retry else 0.15  # colder on retry

        _logger.info(
            "LLM call attempt %d/%d: model=%s base_url=%s headlines=%d temp=%.2f",
            attempt + 1, _MAX_RETRIES, model, base_url, len(news_items), temp,
        )

        # ── API call ──
        try:
            response = client.chat.completions.create(
                model=model,
                messages=[
                    {"role": "system", "content": system_msg},
                    {"role": "user", "content": user_prompt},
                ],
                temperature=temp,
                max_tokens=400,
                # Layer 2: response_format — DeepSeek supports json_object
                response_format={"type": "json_object"},
            )
        except Exception as exc:
            _logger.error("LLM API call failed (attempt %d): %s", attempt + 1, exc)
            if is_retry:
                return None
            continue  # retry once

        raw = response.choices[0].message.content or ""
        _logger.debug("LLM raw (attempt %d):\n%s", attempt + 1, raw[:500])

        # ── Layer 3: Extract and parse JSON ──
        json_str = _extract_json(raw)

        try:
            data = json.loads(json_str)
        except json.JSONDecodeError as exc:
            _logger.warning(
                "JSON parse failed (attempt %d): %s\nExtracted: %s",
                attempt + 1, exc, json_str[:300],
            )
            if not is_retry:
                continue  # retry with stricter prompt
            _logger.error("JSON parse failed on retry — giving up\nRaw: %s", raw[:500])
            return None

        # ── Build + validate result ──
        try:
            result = SentimentResult(
                sentiment_score=float(data["sentiment_score"]),
                sentiment_reason=str(data["sentiment_reason"]),
                predicted_direction=str(data["predicted_direction"]),
            )
        except (KeyError, ValueError, TypeError) as exc:
            _logger.warning(
                "JSON fields missing/wrong (attempt %d): %s\nData: %s",
                attempt + 1, exc, data,
            )
            if not is_retry:
                continue
            return None

        if not result.is_valid():
            _logger.warning(
                "Validation failed (attempt %d): score=%.2f dir=%s reason=%s",
                attempt + 1,
                result.sentiment_score,
                result.predicted_direction,
                result.sentiment_reason,
            )
            if not is_retry:
                continue
            return None

        # ── Internal consistency check ──
        if (result.sentiment_score > 0.15 and result.predicted_direction != "上涨") or \
           (result.sentiment_score < -0.15 and result.predicted_direction != "下跌") or \
           (-0.15 <= result.sentiment_score <= 0.15 and result.predicted_direction != "平盘"):
            _logger.warning(
                "Score/direction mismatch: score=%.2f dir=%s — retrying",
                result.sentiment_score, result.predicted_direction,
            )
            if not is_retry:
                continue
            # On retry, accept it anyway but log
            _logger.warning("Accepting mismatched result on retry")

        _logger.info(
            "LLM result: score=%+.4f dir=%s reason='%s' (attempt %d)",
            result.sentiment_score, result.predicted_direction,
            result.sentiment_reason, attempt + 1,
        )
        return result

    return None
