"""无分红欧式期权计算。纯标准库，不调用模型或外部数据接口。"""

import math
import hashlib
from pathlib import Path


class InputError(ValueError):
    def __init__(self, message, fields=None, kind="invalid_input"):
        super().__init__(message)
        self.message = message
        self.fields = fields or []
        self.kind = kind


LABELS = {
    "spot": "股票现价", "strike": "执行价", "maturity": "剩余期限",
    "rate": "无风险利率", "volatility": "波动率", "option_type": "看涨或看跌",
    "exercise_style": "行权方式", "dividend_yield": "股息率",
    "maturity_unit": "期限单位", "rate_unit": "利率单位",
    "volatility_unit": "波动率单位", "dividend_unit": "股息率单位",
    "spot_change_pct": "股价冲击百分比", "volatility_target_pct": "波动率目标百分比",
    "rate_shift_bp": "利率冲击基点数",
}
SCENARIO_DEFAULTS = {"spot_change_pct": -10, "volatility_target_pct": 40, "rate_shift_bp": 100}
REQUIRED = ("spot", "strike", "maturity", "rate", "volatility", "option_type",
            "exercise_style", "dividend_yield", "maturity_unit", "rate_unit",
            "volatility_unit", "dividend_unit")
GREEK_UNITS = {
    "delta": "元/股价增加1元", "gamma": "Delta/股价增加1元",
    "vega_per_1pct": "元/波动率增加1个百分点",
    "theta_per_day": "元/日历时间经过1天（局部近似）",
    "rho_per_1pct": "元/年化利率增加1个百分点",
}
FORMULAS = {
    "d1": "[ln(S/K) + (r + σ²/2)T] / (σ√T)",
    "d2": "d1 − σ√T",
    "call": "C = S·Φ(d1) − K·exp(−rT)·Φ(d2)",
    "put": "P = K·exp(−rT)·Φ(−d2) − S·Φ(−d1)",
    "parity": "C − P = S − K·exp(−rT)",
}


def number(value, field):
    if isinstance(value, bool):
        raise InputError(f"{LABELS.get(field, field)}必须是数值，不能是布尔值。", [field])
    if isinstance(value, str) and value.strip().endswith("%"):
        raise InputError(f"{LABELS.get(field, field)}请只填数字，单位由旁边的选项指定。", [field])
    try:
        result = float(value)
    except (ValueError, TypeError, OverflowError):
        raise InputError(f"{LABELS.get(field, field)}必须是有效数字。", [field]) from None
    if not math.isfinite(result):
        raise InputError(f"{LABELS.get(field, field)}必须是有限数值。", [field])
    return result


def normalize(raw):
    if not isinstance(raw, dict):
        raise InputError("参数必须是 JSON 对象。")
    missing = [key for key in REQUIRED if key not in raw or raw[key] is None
               or (isinstance(raw[key], str) and not raw[key].strip())]
    if missing:
        raise InputError("请补充：" + "、".join(LABELS[key] for key in missing) + "。", missing, "missing_fields")
    if raw["exercise_style"] != "european":
        raise InputError("本版仅支持欧式期权。美式期权存在提前行权问题，不能直接使用本版模型。", ["exercise_style"], "unsupported")
    if raw["option_type"] not in ("call", "put"):
        raise InputError("请选择看涨或看跌期权。", ["option_type"])
    if raw["maturity_unit"] not in ("years", "days"):
        raise InputError("期限单位必须是 years 或 days。", ["maturity_unit"])
    for key in ("rate", "volatility", "dividend"):
        if raw[key + "_unit"] not in ("percent", "decimal"):
            raise InputError("请明确百分数或小数单位。", [key + "_unit"])
    values = {key: number(raw[key], key) for key in ("spot", "strike", "maturity", "rate", "volatility", "dividend_yield")}
    if values["spot"] <= 0 or values["strike"] <= 0:
        raise InputError("股票现价和执行价必须大于 0。", [key for key in ("spot", "strike") if values[key] <= 0])
    if values["maturity"] < 0:
        raise InputError("剩余期限不能为负数。", ["maturity"])
    if values["volatility"] < 0:
        raise InputError("波动率不能为负数。", ["volatility"])
    if values["dividend_yield"] != 0:
        raise InputError("本版限定无分红股票。非零股息率需要扩展模型，不能直接忽略分红。", ["dividend_yield"], "unsupported")
    values["maturity"] /= 365 if raw["maturity_unit"] == "days" else 1
    for key in ("rate", "volatility"):
        values[key] /= 100 if raw[key + "_unit"] == "percent" else 1
    values.update(option_type=raw["option_type"], exercise_style="european")
    if not all(math.isfinite(v) for v in values.values() if isinstance(v, (int, float))):
        raise InputError("单位换算后超出可计算范围。")
    if abs(values["rate"] * values["maturity"]) > 600:
        raise InputError("利率与期限的组合超出本程序的数值稳定范围。", ["rate", "maturity"], "numeric_limit")
    return values


def normal_cdf(x):
    return 0.5 * math.erfc(-x / math.sqrt(2))


def source_fingerprint():
    return hashlib.sha256(Path(__file__).read_bytes()).hexdigest()[:12]


def normalize_scenario(raw):
    if not isinstance(raw, dict):
        raise InputError("情景设置必须是 JSON 对象。", kind="invalid_scenario")
    unknown = set(raw) - set(SCENARIO_DEFAULTS)
    if unknown:
        raise InputError("不支持的情景字段：" + "、".join(sorted(unknown)), kind="invalid_scenario")
    settings = {key: number(raw.get(key, default), key) for key, default in SCENARIO_DEFAULTS.items()}
    if settings["spot_change_pct"] <= -100:
        raise InputError("股价冲击必须大于 -100%，以保证情景股价为正。", ["spot_change_pct"], "invalid_scenario")
    if settings["volatility_target_pct"] < 0:
        raise InputError("波动率目标不能为负数。", ["volatility_target_pct"], "invalid_scenario")
    return settings


def price_pair(spot, strike, maturity, rate, volatility):
    discounted = strike * math.exp(-rate * maturity)
    if maturity == 0:
        return max(spot - strike, 0.0), max(strike - spot, 0.0), None, None
    if volatility == 0:
        return max(spot - discounted, 0.0), max(discounted - spot, 0.0), None, None
    root = math.sqrt(maturity)
    d1 = ((math.log(spot) - math.log(strike)) / (volatility * root)
          + rate * root / volatility + volatility * root / 2)
    d2 = d1 - volatility * root
    # 先计算虚值一侧，再使用平价关系，减少深度实值时的相减损失。
    if spot >= discounted:
        put = max(discounted * normal_cdf(-d2) - spot * normal_cdf(-d1), 0.0)
        call = put + spot - discounted
    else:
        call = max(spot * normal_cdf(d1) - discounted * normal_cdf(d2), 0.0)
        put = call + discounted - spot
    return call, put, d1, d2


def valuation(params):
    s, k, t, r, v = (params[key] for key in ("spot", "strike", "maturity", "rate", "volatility"))
    call, put, d1, d2 = price_pair(s, k, t, r, v)
    kind = params["option_type"]
    greeks = dict.fromkeys(GREEK_UNITS)
    note = None
    if t == 0:
        note = "已到期：按到期收益计算。本版不报告到期时的 Greeks。"
    elif v == 0:
        note = "零波动率：按确定性贴现收益计算。本版不报告此退化情形的 Greeks。"
    else:
        density = math.exp(-d1 * d1 / 2) / math.sqrt(2 * math.pi)
        root = math.sqrt(t)
        discounted = k * math.exp(-r * t)
        theta_diffusion = -s * density * v / (2 * root)
        if kind == "call":
            delta = normal_cdf(d1)
            theta = theta_diffusion - r * discounted * normal_cdf(d2)
            rho = t * discounted * normal_cdf(d2)
        else:
            # 使用右尾概率，避免深度虚值看跌期权的微小Delta在减1时消失。
            delta = -normal_cdf(-d1)
            theta = theta_diffusion + r * discounted * normal_cdf(-d2)
            rho = -t * discounted * normal_cdf(-d2)
        greeks = {
            "delta": delta, "gamma": density / (s * v * root),
            "vega_per_1pct": s * density * root / 100,
            "theta_per_day": theta / 365, "rho_per_1pct": rho / 100,
        }
    return {"price": call if kind == "call" else put, "call_price": call,
            "put_price": put, "d1": d1, "d2": d2, "greeks": greeks,
            "greek_units": GREEK_UNITS, "boundary_note": note}


def crr_price(spot, strike, maturity, rate, volatility, option_type, steps):
    if maturity == 0 or volatility == 0:
        return price_pair(spot, strike, maturity, rate, volatility)[0 if option_type == "call" else 1]
    dt = maturity / steps
    a = volatility * math.sqrt(dt)
    probability = math.expm1(rate * dt + a) / math.expm1(2 * a)
    if not 0 <= probability <= 1:
        raise ArithmeticError("当前步数下风险中性概率不在 [0,1]，CRR 网格不适用；不能当作验证通过。")
    discount = math.exp(-rate * dt)
    sign = 1 if option_type == "call" else -1
    log_s = math.log(spot)
    values = [max(sign * (math.exp(log_s + (2 * j - steps) * a) - strike), 0.0)
              for j in range(steps + 1)]
    for size in range(steps, 0, -1):
        values = [discount * (probability * values[j + 1] + (1 - probability) * values[j])
                  for j in range(size)]
    return values[0]


def analyze(raw):
    params = normalize(raw)
    settings = normalize_scenario(raw.get("scenario", {}))
    try:
        return _analyze(params, settings)
    except InputError:
        raise
    except (OverflowError, ZeroDivisionError, ValueError) as error:
        raise InputError("参数组合超出数值稳定范围，请调整参数。没有生成替代价格。", kind="numeric_limit") from error


def _analyze(params, settings):
    base = valuation(params)
    s, k, t, r, v = (params[key] for key in ("spot", "strike", "maturity", "rate", "volatility"))
    is_call = params["option_type"] == "call"
    discounted = k * math.exp(-r * t)
    lower = max((s - discounted) if is_call else (discounted - s), 0.0)
    upper = s if is_call else discounted
    tolerance = 1e-9 * max(1, s, discounted)
    parity_error = base["call_price"] - base["put_price"] - (s - discounted)
    checks = [
        {"name": "输入合法性与模型范围", "status": "pass", "detail": "欧式、无分红；参数及单位已校验。"},
        {"name": "无套利价格边界", "status": "pass" if lower - tolerance <= base["price"] <= upper + tolerance else "fail",
         "detail": f"{lower:.8g} ≤ 价格 ≤ {upper:.8g}", "lower": lower, "upper": upper},
        {"name": "看涨看跌平价", "status": "pass" if abs(parity_error) <= tolerance else "fail",
         "detail": f"残差 {parity_error:.3g}；双方价格由同一模型生成，属于内部一致性检查。", "residual": parity_error},
    ]
    scenarios = []
    spot_target = s * (1 + settings["spot_change_pct"] / 100)
    vol_target = settings["volatility_target_pct"] / 100
    rate_target = r + settings["rate_shift_bp"] / 10000
    if not math.isfinite(spot_target) or spot_target <= 0:
        raise InputError("股价情景超出数值范围。", ["spot_change_pct"], "numeric_limit")
    if not math.isfinite(rate_target) or abs(rate_target * t) > 600:
        raise InputError("利率情景与期限组合超出数值范围。", ["rate_shift_bp"], "numeric_limit")
    for title, field, value in (
        (f"股价变动 {settings['spot_change_pct']:+g}%", "spot", spot_target),
        (f"波动率设为 {settings['volatility_target_pct']:g}%", "volatility", vol_target),
        (f"利率变动 {settings['rate_shift_bp']:+g} bp", "rate", rate_target),
    ):
        changed = dict(params, **{field: value})
        result = valuation(changed)
        scenarios.append({"title": title, "changed_field": field, "changed_value": value,
                          "price": result["price"], "price_change": result["price"] - base["price"],
                          "change_pct": (result["price"] / base["price"] - 1) * 100 if base["price"] > 1e-12 else None,
                          "parameters": changed})
    spot_difference = scenarios[0]["price"] - base["price"]
    spot_ok = spot_difference * (spot_target - s) * (1 if is_call else -1) >= -tolerance * max(1, abs(spot_target - s))
    vol_difference = scenarios[1]["price"] - base["price"]
    vol_ok = vol_difference >= -tolerance if v <= vol_target else vol_difference <= tolerance
    rate_difference = scenarios[2]["price"] - base["price"]
    rate_ok = rate_difference * (rate_target - r) * (1 if is_call else -1) >= -tolerance * max(1, abs(rate_target - r))
    checks.append({"name": "情景变化方向", "status": "pass" if spot_ok and vol_ok and rate_ok else "fail",
                   "detail": "分别检查股价、波动率和利率的单因素敏感性方向；波动率使用目标水平，利率100 bp等于1个百分点。"})
    approximations = approximation_comparison(base, scenarios, params)
    cross = {"rows": [], "tolerance": max(.01, abs(base["price"]) * .005), "status": "skipped"}
    if t == 0 or v == 0:
        cross["detail"] = "到期或零波动率退化情形，采用解析极限；跳过普通 CRR 网格验证。"
    else:
        try:
            for steps in (200, 500, 1000):
                tree = crr_price(s, k, t, r, v, params["option_type"], steps)
                if not math.isfinite(tree):
                    raise ArithmeticError("CRR 结果非有限数值。")
                cross["rows"].append({"steps": steps, "price": tree, "absolute_error": abs(tree - base["price"])})
            error = cross["rows"][-1]["absolute_error"]
            cross["status"] = "pass" if error <= cross["tolerance"] else "fail"
            cross["detail"] = f"1000 步绝对误差 {error:.6g} 元，阈值 {cross['tolerance']:.6g} 元。步数增加不保证误差单调下降。"
        except (ArithmeticError, ValueError) as error:
            cross["detail"] = "未完成交叉验证：" + str(error)
    checks.append({"name": "CRR 二叉树交叉验证", "status": cross["status"], "detail": cross["detail"]})
    curve = []
    curve_min, curve_max = min(.6 * s, spot_target), max(1.4 * s, spot_target)
    grid = {curve_min + (curve_max - curve_min) * index / 40 for index in range(41)}
    grid.add(s)
    for curve_s in sorted(grid):
        pair = price_pair(curve_s, k, t, r, v)
        curve.append({"spot": curve_s, "price": pair[0 if is_call else 1]})
    interpretation = [
        f"模型给出的理论{('看涨' if is_call else '看跌')}期权价值为 {base['price']:.8g} 元/单位标的，不含合约乘数、交易费用或买卖价差。",
        "股价下降通常降低看涨期权价值。" if is_call else "股价下降通常提高看跌期权价值。",
        "提高波动率通常提高欧式期权价值；Greeks 是其他条件不变时的局部敏感性，不能代替大幅冲击的重新定价。",
        "假设股价服从几何布朗运动、利率和波动率恒定、无分红、可连续对冲且市场无摩擦。历史或主观波动率不是未来波动率的保证。",
    ]
    if base["boundary_note"]:
        interpretation.insert(1, base["boundary_note"])
    result = {"parameters": params, "valuation": base, "scenarios": scenarios, "checks": checks,
              "cross_validation": cross, "curve": curve, "interpretation": interpretation,
              "scenario_settings": settings, "approximation_comparison": approximations,
              "formulas": FORMULAS, "data_source": "用户手工输入的教学参数；未获取实时行情。",
              "model": "Black–Scholes（欧式、无分红）", "ai_enabled": False,
              "engine_version": source_fingerprint(),
              "overall_status": "fail" if any(c["status"] == "fail" for c in checks) else
              ("partial" if any(c["status"] == "skipped" for c in checks) else "pass")}
    ensure_finite(result)
    return result


def approximation_comparison(base, scenarios, params):
    greeks, rows = base["greeks"], []
    ds = scenarios[0]["changed_value"] - params["spot"]
    dv_pp = (scenarios[1]["changed_value"] - params["volatility"]) * 100
    dr_pp = (scenarios[2]["changed_value"] - params["rate"]) * 100
    methods = [
        (0, "Delta 一阶近似", "ΔV ≈ Delta × ΔS", None if greeks["delta"] is None else greeks["delta"] * ds),
        (0, "Delta＋Gamma 二阶近似", "ΔV ≈ Delta × ΔS + ½ × Gamma × (ΔS)²",
         None if greeks["delta"] is None else greeks["delta"] * ds + .5 * greeks["gamma"] * ds ** 2),
        (0, "完整重新定价", "ΔV = V(情景参数) − V(基准参数)", scenarios[0]["price_change"]),
        (1, "Vega 一阶近似", "ΔV ≈ Vega(每百分点) × 波动率变化(百分点)",
         None if greeks["vega_per_1pct"] is None else greeks["vega_per_1pct"] * dv_pp),
        (2, "Rho 一阶近似", "ΔV ≈ Rho(每百分点) × 利率变化(百分点)",
         None if greeks["rho_per_1pct"] is None else greeks["rho_per_1pct"] * dr_pp),
    ]
    for index, method, formula, estimate in methods:
        actual = scenarios[index]["price_change"]
        rows.append({"scenario": scenarios[index]["title"], "method": method, "formula": formula,
                     "estimated_change": estimate, "estimated_price": None if estimate is None else base["price"] + estimate,
                     "actual_change": actual, "absolute_error": None if estimate is None else abs(estimate - actual)})
    if greeks["delta"] is None:
        note = "到期或零波动率时，本版不报告Greeks近似；完整重新定价仍有效。"
    elif ds == 0:
        note = "本次没有股价冲击，不能据此判断一阶与二阶近似的优劣。"
    elif rows[1]["absolute_error"] < rows[0]["absolute_error"]:
        note = "本次股价冲击下，加入Gamma后的二阶近似更接近完整重新定价；该结论不保证对其他参数或冲击同样成立。"
    else:
        note = "本次加入Gamma并未缩小误差。局部展开不保证在较大冲击下更准确，应以完整重新定价为准。"
    return {"rows": rows, "note": note,
            "caveat": "各情景只改变一个因素。近似价格可能为负或越过无套利边界，保留原始近似值以展示误差，不截断为合法模型价格。"}


def ensure_finite(value):
    if isinstance(value, float) and not math.isfinite(value):
        raise InputError("出现非有限计算结果，本次结果已拒绝输出。", kind="numeric_limit")
    if isinstance(value, dict):
        for item in value.values():
            ensure_finite(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            ensure_finite(item)


def course_example():
    return {"spot": 100, "strike": 105, "maturity": .5, "maturity_unit": "years",
            "rate": 2, "rate_unit": "percent", "volatility": 25, "volatility_unit": "percent",
            "option_type": "call", "exercise_style": "european", "dividend_yield": 0,
            "dividend_unit": "percent"}
