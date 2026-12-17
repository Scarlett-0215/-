"""独立参考程序：用复合 Simpson 积分计算 Φ，不导入正式计算模块。"""

import json
import math


def integrated_normal(x):
    if x == 0:
        return .5
    end = min(abs(x), 10.0)
    count = 4096
    step = end / count
    total = 1 + math.exp(-end * end / 2)
    for index in range(1, count):
        total += (4 if index % 2 else 2) * math.exp(-(index * step) ** 2 / 2)
    area = total * step / (3 * math.sqrt(2 * math.pi))
    return .5 + math.copysign(area, x)


def reference_price(spot, strike, maturity, rate, volatility, option_type="call"):
    if maturity == 0:
        payoff = spot - strike if option_type == "call" else strike - spot
        return max(payoff, 0.0)
    discounted = strike / math.exp(rate * maturity)
    if volatility == 0:
        return max(spot - discounted if option_type == "call" else discounted - spot, 0.0)
    total_volatility = volatility * math.sqrt(maturity)
    first = (math.log(spot / strike) + rate * maturity) / total_volatility + total_volatility / 2
    second = first - total_volatility
    if option_type == "call":
        return spot * integrated_normal(first) - discounted * integrated_normal(second)
    return discounted * integrated_normal(-second) - spot * integrated_normal(-first)


def reference_answers():
    scenarios = [("课程示例看涨", 100, .25, "call"), ("课程示例看跌", 100, .25, "put"),
                 ("股价下降10%", 90, .25, "call"), ("波动率设为40%", 100, .4, "call")]
    return [{"case": label, "spot": s, "strike": 105, "maturity_years": .5,
             "rate_decimal": .02, "volatility_decimal": v, "option_type": kind,
             "reference_price": reference_price(s, 105, .5, .02, v, kind),
             "method": "Black–Scholes 独立实现；正态分布使用4096分段 Simpson 积分"}
            for label, s, v, kind in scenarios]


if __name__ == "__main__":
    print(json.dumps(reference_answers(), ensure_ascii=False, indent=2))
