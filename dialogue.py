"""面向中文期权教学问题的规则对话。无外部模型调用。"""

import re
from engine import REQUIRED, LABELS

NUM = r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)"
FIELDS = {
    "spot": r"股票现价|股票价格|现价|股价",
    "strike": r"执行价|行权价",
    "rate": r"无风险利率|无风险年化连续复利利率|无风险年化利率|利率",
    "volatility": r"年化波动率|波动率",
    "dividend_yield": r"年化股息率|股息率|分红率",
}


def prepare(text, previous):
    if not isinstance(text, str) or not text.strip() or len(text) > 2000:
        return {"status": "need_input", "state": previous, "message": "请输入2000字以内的期权问题。"}
    state = {key: value for key, value in previous.items() if key in (*REQUIRED, "rate_convention", "scenario")}
    if re.search(r"重新开始|清空参数|新问题", text):
        state = {}
    if re.search(r"美式|american|亚式|障碍期权|有分红|存在分红", text, re.I):
        return {"status": "unsupported", "state": state,
                "message": "本助手只支持无分红股票的欧式看涨和看跌期权。该产品超出计算范围，不能直接使用本工具。"}
    matched = False
    for key, aliases in FIELDS.items():
        match = re.search(r"(?:" + aliases + r")\s*(?:改为|改成|设为|设成|为|是|=|：|:)?\s*(" + NUM + r")\s*(%|％|百分比|小数)?", text)
        if match:
            matched = True
            state[key] = float(match[1])
            unit_key = {"rate": "rate_unit", "volatility": "volatility_unit", "dividend_yield": "dividend_unit"}.get(key)
            if unit_key:
                state.pop(unit_key, None)
                if match[2]:
                    state[unit_key] = "decimal" if match[2] == "小数" else "percent"
                elif key == "dividend_yield" and float(match[1]) == 0:
                    state[unit_key] = "percent"
    if "连续复利" in text:
        state["rate_convention"] = "continuous"
        matched = True
    if re.search(r"单利|按年复利", text):
        state.pop("rate_convention", None)
    if "无分红" in text or "不分红" in text:
        state.update(dividend_yield=0, dividend_unit="percent")
        matched = True
    if "欧式" in text or re.search(r"european", text, re.I):
        state["exercise_style"] = "european"
        matched = True
    call, put = bool(re.search(r"看涨|认购|\bcall\b", text, re.I)), bool(re.search(r"看跌|认沽|\bput\b", text, re.I))
    if call and put:
        return {"status": "need_input", "state": state, "message": "请一次选择看涨或看跌期权。"}
    if call or put:
        state["option_type"] = "call" if call else "put"
        matched = True
    half = re.search(r"半年", text)
    maturity = re.search(r"(" + NUM + r")\s*(年|个月|月|天|日)", text)
    if half:
        state.update(maturity=0.5, maturity_unit="years")
        matched = True
    elif maturity:
        value, unit = float(maturity[1]), maturity[2]
        if "交易日" in text:
            return {"status": "need_input", "state": state, "message": "请提供自然日或年数，当前工具采用 ACT/365，不能直接把交易日当自然日。"}
        state.update(maturity=value / 12 if unit in ("个月", "月") else value,
                     maturity_unit="days" if unit in ("天", "日") else "years")
        matched = True
    elif re.search(r"已经到期|已到期", text):
        state.update(maturity=0, maturity_unit="years")
        matched = True
    scenario = dict(state.get("scenario", {}))
    shock = re.search(r"股价\s*(下跌|下降|上涨|上升)\s*(" + NUM + r")\s*[%％]", text)
    if shock:
        scenario["spot_change_pct"] = float(shock[2]) * (-1 if shock[1] in ("下跌", "下降") else 1)
        state["scenario"] = scenario
        matched = True
    missing = [key for key in REQUIRED if key not in state]
    if "rate_convention" not in state:
        missing.append("rate_convention")
    labels = dict(LABELS, rate_convention="利率口径（请确认年化连续复利）")
    if missing:
        return {"status": "need_input", "state": state, "missing": missing,
                "message": "请补充或确认" + "、".join(labels[key] for key in missing) + "。百分数请带%，例如25%。"}
    if not matched and not re.search(r"计算|定价|重算|分析|核查", text):
        return {"status": "need_input", "state": state, "message": "请明确要修改的期权参数或输入“计算”。当前规则未识别这条请求，尚未重新定价。"}
    return {"status": "ready", "state": state,
            "parameters": {k: v for k, v in state.items() if k != "rate_convention"}}


def explain(record):
    result = record["result"]
    val = result["valuation"]
    checks = "；".join(c["name"] + " " + c["status"] for c in result["checks"])
    return ("理论价格为 " + format(val["price"], ".8f") + " 元/单位标的。\n"
            + "参数来自本轮确认和已确认的上下文，数值由 Python Black–Scholes 计算。\n"
            + "核查结果：" + checks + "。\n"
            + "\n".join(result["interpretation"])
            + "\n完整参数、Greeks、情景与计算依据请查看下方分析和本次报告。情景为单因素独立比较，未指定的冲击采用界面教学设定。")
