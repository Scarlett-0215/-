"""WorkBuddy 期权工具。仅访问本机期权实验室，由原有服务计算和留存记录。"""

import argparse
import http.client
import json
import math
import sys


def number(value):
    value = float(value)
    if not math.isfinite(value):
        raise argparse.ArgumentTypeError("请输入有限数值")
    return value


def inputs():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    for key in ("spot", "strike", "maturity", "rate", "volatility", "dividend_yield"):
        parser.add_argument("--" + key, type=number, required=True)
    for key in ("maturity_unit", "rate_unit", "volatility_unit", "dividend_unit",
                "option_type", "exercise_style"):
        parser.add_argument("--" + key, required=True)
    shocks = ("spot_change_pct", "volatility_target_pct", "rate_shift_bp")
    for key in shocks:
        parser.add_argument("--" + key, type=number, default=argparse.SUPPRESS)
    raw = vars(parser.parse_args())
    scenario = {key: raw.pop(key) for key in shocks if key in raw}
    if scenario:
        raw["scenario"] = scenario
    return raw


def request(port, path, raw=None):
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=4)
    try:
        if raw is None:
            connection.request("GET", path)
        else:
            connection.request("POST", path, json.dumps(raw, allow_nan=False),
                               {"Content-Type": "application/json"})
        response = connection.getresponse()
        if response.status not in (200, 400, 422):
            raise ValueError("服务响应异常")
        data = json.loads(response.read(512 * 1024))
        if not isinstance(data, dict):
            raise ValueError("服务响应格式异常")
        return data
    finally:
        connection.close()


def calculate(raw):
    for port in range(8765, 8776):
        try:
            health = request(port, "/api/health")
        except (OSError, http.client.HTTPException, ValueError):
            continue
        if health.get("app") == "option-lab-local-v2":
            break
    else:
        return {"status": "error", "message": "找不到期权实验室，请先双击项目中的 start.cmd。"}
    record = request(port, "/api/calculate", raw)
    if record.get("raw_input") != raw:
        raise ValueError("参数不匹配")
    if record.get("status") == "rejected":
        return record
    if record.get("status") != "success":
        raise ValueError("计算未成功")
    record["result"].pop("curve", None)
    record["report_url"] = f"http://127.0.0.1:{port}/report/{record['request_id']}"
    return record


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    try:
        answer = calculate(inputs())
    except (OSError, http.client.HTTPException, ValueError, KeyError, TypeError):
        answer = {"status": "error", "message": "未能核实本次结果，请检查本机服务。"}
    print(json.dumps(answer, ensure_ascii=False, allow_nan=False))
    sys.exit(0 if answer["status"] == "success" else 1)
