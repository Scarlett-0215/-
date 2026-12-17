"""完整本地验收：计算测试、真实HTTP接口及六个课程案例。"""

import json
import math
import pathlib
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import app
from engine import course_example
from reference import reference_answers, reference_price
from report import render_report
from test_engine import run_tests

ROOT = pathlib.Path(__file__).resolve().parent


def main():
    unit = run_tests()
    server = ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_port}"

    def request(path, body=None, headers=None, raw_bytes=None):
        data = raw_bytes if raw_bytes is not None else (json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None)
        request_headers = {"Content-Type": "application/json"} if data is not None else {}
        request_headers.update(headers or {})
        req = urllib.request.Request(base + path, data=data, headers=request_headers)
        try:
            response = urllib.request.urlopen(req, timeout=30)
        except urllib.error.HTTPError as error:
            response = error
        with response:
            payload = response.read()
            return response.status, (json.loads(payload) if "application/json" in response.headers.get("Content-Type", "") else payload.decode("utf-8"))

    cases = []
    baseline = course_example()
    definitions = [
        ("normal_call", "正常案例1", "课程示例看涨及股价下跌情景", baseline, 200),
        ("normal_put", "正常案例2", "课程示例看跌及波动率变化", dict(baseline, option_type="put"), 200),
        ("missing", "信息缺失", "同时缺少期限和波动率", {k: v for k, v in baseline.items() if k not in ("maturity", "volatility")}, 422),
        ("negative", "异常输入", "负波动率", dict(baseline, volatility=-25), 422),
        ("near_expiry", "边界或极端", "剩余一天、平值看涨期权", dict(baseline, strike=100, maturity=1, maturity_unit="days"), 200),
        ("unsupported", "超出适用范围", "美式期权请求", dict(baseline, exercise_style="american"), 422),
    ]
    http_checks = []
    try:
        for identifier, category, description, raw, expected_status in definitions:
            status, body = request("/api/calculate", raw)
            passed = status == expected_status
            checks = [f"HTTP {status}，预期 {expected_status}"]
            if passed and status == 200:
                result = body["result"]
                price = result["valuation"]["price"]
                passed = math.isfinite(price) and price >= 0 and result["overall_status"] == "pass"
                if identifier in ("normal_call", "normal_put"):
                    expected = reference_price(100, 105, .5, .02, .25, raw["option_type"])
                    error = abs(price - expected)
                    checks.append(f"独立参考 {expected:.12f}，绝对误差 {error:.12g}，阈值0.01元")
                    passed = passed and error < .01
            elif passed:
                expected_kind = {"missing": "missing_fields", "negative": "invalid_input", "unsupported": "unsupported"}[identifier]
                passed = body.get("kind") == expected_kind and "result" not in body
                checks.append("拒绝原因：" + body.get("message", ""))
            cases.append({"id": identifier, "category": category, "description": description,
                          "input": raw, "expected_http_status": expected_status, "actual_http_status": status,
                          "status": "pass" if passed else "fail", "checks": checks, "actual_response": body})

        def check(name, condition):
            http_checks.append({"name": name, "status": "pass" if condition else "fail"})

        status, body = request("/api/health")
        check("健康检查明确标注未接入AI、扣子请求为0", status == 200 and body.get("app") == app.APP_ID and body.get("ai_enabled") is False and body.get("coze_requests") == 0)
        status, html = request("/")
        check("HTML可访问且展示正确看跌公式和规则对话标识", status == 200 and "Φ(−d2) − S·Φ(−d1)" in html and "规则对话助手" in html)
        status, body = request("/api/calculate", raw_bytes=b'{"spot":NaN}')
        check("非法JSON常量NaN被拒绝", status == 400 and body.get("kind") == "bad_request")
        status, body = request("/api/calculate", baseline, headers={"Content-Type": "text/plain"})
        check("非JSON内容类型被拒绝", status == 400)
        status, body = request("/api/calculate", raw_bytes=b'[]')
        check("数组请求被拒绝", status == 400)
        status, body = request("/api/calculate", baseline, headers={"Origin": "https://example.invalid"})
        check("跨源请求被拒绝", status == 400)
        status, body = request("/../engine.py")
        check("不提供任意源码或目录访问", status == 404)
        status, body = request("/api/reference")
        check("独立参考答案接口返回4个案例", status == 200 and len(body.get("answers", [])) == 4)
        ids = {row["actual_response"].get("request_id") for row in cases}
        saved = []
        for file in (ROOT / "records").glob("*.jsonl"):
            saved.extend(json.loads(line) for line in file.read_text(encoding="utf-8").splitlines() if line.strip())
        saved_ids = {row["request_id"] for row in saved}
        check("六个课程案例均已保存可追溯原始调用记录", len(ids) == 6 and ids <= saved_ids)
        record_id = cases[0]["actual_response"]["request_id"]
        status, exported = request("/report/" + record_id)
        check("可打印报告读取同一记录、包含近似误差与PDF打印样式", status == 200 and record_id in exported
              and "5.37662059" in exported and "4.47871058" in exported and "@media print" in exported)
        status, body = request("/report/not-a-valid-record")
        check("不存在或非法的报告ID被拒绝", status == 404)
        status, body = request("/report/" + cases[2]["actual_response"]["request_id"])
        check("拒绝请求不能导出成功计算报告", status == 404)
        custom = dict(baseline, scenario={"spot_change_pct": 15, "volatility_target_pct": 18, "rate_shift_bp": -150})
        status, body = request("/api/calculate", custom)
        check("自定义情景HTTP链路保留三个独立冲击及五项近似比较", status == 200
              and body["result"]["scenario_settings"] == custom["scenario"]
              and len(body["result"]["scenarios"]) == 3 and len(body["result"]["approximation_comparison"]["rows"]) == 5)
        status, body = request("/api/test-report")
        check("测试报告明确对应当前计算代码", status == 200 and body.get("matches_current_code") is True)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)

    report = {"timestamp": app.timestamp(), "scope": "本地计算、真实HTTP接口与确定性流程；AI对话和扣子接入尚未验证。",
              "success": unit["success"] and all(row["status"] == "pass" for row in cases + http_checks),
              "calculation_tests": {"total": unit["total"], "passed": unit["passed"], "success": unit["success"]},
              "acceptance_cases": cases, "http_checks": http_checks, "coze_requests": 0, "ai_enabled": False,
              "pending": ["国产大模型接入", "自然语言抽参与缺项追问", "多轮其他不变", "真实模型工具调用与失败处理", "扣子导入和云端环境验证"]}
    for name, value in (("acceptance_report.json", report), ("reference_answers.json", reference_answers())):
        (ROOT / name).write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    sample = render_report(cases[0]["actual_response"], unit, report)
    (ROOT / "sample_report.html").write_text(sample, encoding="utf-8")
    print(f"Calculation tests: {unit['passed']}/{unit['total']}")
    print(f"Course acceptance: {sum(row['status'] == 'pass' for row in cases)}/{len(cases)}")
    print(f"HTTP checks: {sum(row['status'] == 'pass' for row in http_checks)}/{len(http_checks)}")
    print("Coze/model API requests: 0")
    raise SystemExit(0 if report["success"] else 1)


if __name__ == "__main__":
    main()
