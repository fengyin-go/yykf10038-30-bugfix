"""拨付金额解析与合计口径。

业务约定（见资金使用种子数据备注「万元为单位」与本期核对场景）：
- 拨付金额的合计单位统一为 **万元**；
- 可进入拨付合计 / 分卷覆盖 / 报告发布依据的，必须是「可核准的小数金额」：
  数值类型，或形如 ``12.01``、``12.01万元``、``120,100.00元`` 的阿拉伯小数文本；
- 手写中文大写/中文数字（如「十二万元」「壹拾贰万元整」）以及无法识别的描述
  （如「金额待补」）一律判定为不可解析，交给拨付差错待核联处理，
  **绝不**在汇总时静默按 0 元计入。

中文数字转换仅用于待核联上的「手写面额参考」展示，不参与任何合计。
"""
from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation
from typing import Any

# 阿拉伯小数：支持千分位逗号、正负号（金额一般为正，解析器不做业务拦截）
_DECIMAL_CORE_RE = re.compile(r"^[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?$")
_CURRENCY_RE = re.compile(r"[¥￥$€£\s]")

_CN_DIGIT = {
    "零": 0, "〇": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4,
    "五": 5, "六": 6, "七": 7, "八": 8, "九": 9,
    "壹": 1, "贰": 2, "叁": 3, "肆": 4, "伍": 5, "陆": 6,
    "柒": 7, "捌": 8, "玖": 9,
}
_CN_SMALL_UNIT = {"十": 10, "拾": 10, "百": 100, "佰": 100, "千": 1000, "仟": 1000}
_CN_BIG_UNIT = {"万": 10000, "萬": 10000, "亿": 100000000, "億": 100000000}


def parse_chinese_numeral(text: str) -> float | None:
    """把中文数字（含十/百/千/万/亿）转换为数值；无法识别返回 None。

    仅用于手写面额参考，例如 ``十二万元`` -> 12.0、``壹拾贰万零壹佰`` -> 120100.0。
    """
    if not text:
        return None
    total = 0
    section = 0  # 当前万/亿小节内的累计
    number = 0  # 当前数字位
    saw_any = False
    for ch in text:
        if ch in _CN_DIGIT:
            number = _CN_DIGIT[ch]
            saw_any = True
        elif ch in _CN_SMALL_UNIT:
            section += (number if number else 1) * _CN_SMALL_UNIT[ch]
            number = 0
            saw_any = True
        elif ch in _CN_BIG_UNIT:
            section += number
            # 万/亿 小节：section 为该单位前的数值
            total += section * _CN_BIG_UNIT[ch]
            section = 0
            number = 0
            saw_any = True
        elif ch in ("元", "圆", "块", "整", "正", "角", "分"):
            continue
        else:
            # 遇到阿拉伯数字或其他字符时尝试即时处理；这里只服务纯中文场景
            if ch.isdigit():
                number = int(ch)
                saw_any = True
    value = total + section + number
    return float(value) if saw_any and value > 0 else None


def parse_amount(raw: Any) -> dict[str, Any]:
    """解析一笔拨付金额。

    返回结构：
    ``{raw, text, parseable, value_wan, amount_decimal, unit, reason, face_hint_wan}``

    - ``parseable=True`` 时 ``value_wan`` 为以万元计的 float，
      ``amount_decimal`` 为规范化小数字符串（用于 Decimal 精确合计）；
    - ``parseable=False`` 时 ``value_wan is None``，``reason`` 说明坏项原因；
      若文本含可辨认的中文面额，``face_hint_wan`` 给出仅供参考的手写面额。
    """
    base: dict[str, Any] = {
        "raw": raw,
        "text": "" if raw is None else str(raw),
        "parseable": False,
        "value_wan": None,
        "amount_decimal": None,
        "unit": None,
        "reason": None,
        "face_hint_wan": None,
    }

    if raw is None or (isinstance(raw, str) and not raw.strip()):
        base["reason"] = "拨付金额为空，无法解析为可合计的小数金额"
        return base

    # 数值类型：本系统金额字段口径即万元（种子数据 150.0 表示 150 万元）
    if isinstance(raw, bool):
        base["reason"] = f"拨付金额「{raw}」不是有效的金额数值"
        return base
    if isinstance(raw, (int, float, Decimal)):
        try:
            decimal_value = Decimal(str(raw))
        except InvalidOperation:
            base["reason"] = f"拨付金额「{raw}」无法解析"
            return base
        if not decimal_value.is_finite():
            base["reason"] = f"拨付金额「{raw}」不是有限数值"
            return base
        base.update(
            parseable=True,
            value_wan=float(decimal_value),
            amount_decimal=str(decimal_value),
            unit="万元",
            reason=None,
        )
        return base

    text = str(raw).strip()
    base["text"] = text
    # 全角逗号/空白归一
    normalized = text.replace("　", "").replace("，", ",")
    cleaned = _CURRENCY_RE.sub("", normalized).strip()

    has_wan = "万" in cleaned or "萬" in cleaned
    has_yuan = any(ch in cleaned for ch in ("元", "圆", "塊", "块"))

    # 手写中文面额参考（不参与合计）。中文转换器已把「万/亿」乘进数值，
    # 得到的是以「元」为量纲的面额；带万或元单位时折算回万元。
    cn_hint = parse_chinese_numeral(cleaned)
    if cn_hint is not None:
        base["face_hint_wan"] = cn_hint / 10000.0 if (has_wan or has_yuan) else cn_hint

    # 剥掉单位与「整/正」等尾缀，只留数字核心
    core = cleaned
    for token in ("万元", "萬元", "万", "萬", "元", "圆", "塊", "块", "整", "正"):
        core = core.replace(token, "")
    core = core.strip()
    core_numeric = core.replace(",", "")

    if _DECIMAL_CORE_RE.match(core_numeric):
        try:
            core_decimal = Decimal(core_numeric)
        except InvalidOperation:
            core_decimal = None
        if core_decimal is not None and core_decimal.is_finite() and core_decimal >= 0:
            if has_wan:
                # 数字本身以万为单位（12.01万元 / 12万）
                value_decimal = core_decimal
                unit = "万元"
            elif has_yuan:
                # 数字以元为单位（120100元），折算为万元
                value_decimal = core_decimal / Decimal(10000)
                unit = "元"
            else:
                # 无单位时按系统统一口径「万元」处理
                value_decimal = core_decimal
                unit = "万元（默认口径）"
            canonical = format_decimal(value_decimal)
            base.update(
                parseable=True,
                value_wan=float(value_decimal),
                amount_decimal=canonical,
                unit=unit,
                reason=None,
            )
            return base

    hint = f"（手写面额约 {base['face_hint_wan']:.2f} 万元，仅供核对参考）" if base["face_hint_wan"] else ""
    base["reason"] = (
        f"拨付金额「{text}」无法解析为可核准的小数金额"
        f"（需为以万元计的阿拉伯小数，如 12.01 或 12.01万元）{hint}"
    )
    return base


def format_decimal(value: Decimal, *, max_places: int = 6) -> str:
    """规范化 Decimal 文本：去掉多余尾零（12.0100 -> 12.01）。"""
    quantized = value.quantize(Decimal(1).scaleb(-max_places))
    text = f"{quantized:.{max_places}f}".rstrip("0").rstrip(".")
    return text or "0"


def sum_amounts_wan(amounts: list[Decimal | str | float]) -> float:
    """按 Decimal 精确求和后返回 float（万元），避免 12.01+0.01 的浮点尾差。"""
    total = Decimal("0")
    for value in amounts:
        if isinstance(value, Decimal):
            total += value
        else:
            total += Decimal(str(value))
    return float(total.quantize(Decimal("0.0001")))


def format_wan(value: float | int | Decimal | None) -> str:
    """金额展示：万元，保留最多 4 位小数并去掉多余的 0。"""
    if value is None:
        return "—"
    return f"{format_decimal(Decimal(str(value)), max_places=4)} 万元"
