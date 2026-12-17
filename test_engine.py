"""运行：python test_engine.py；报告写入 test_report.json。"""

import copy
import datetime
import json
import math
import pathlib
import unittest
import html

from engine import InputError, analyze, course_example, crr_price, normalize, valuation, source_fingerprint
from reference import reference_answers, reference_price
from report import render_report


class FinancialTests(unittest.TestCase):
    def setUp(self):
        self.raw = course_example()

    def test_normal_call_reference(self):
        "正常案例1：课程看涨价格与独立积分参考程序一致。"
        result = analyze(self.raw)
        expected = reference_price(100, 105, .5, .02, .25)
        self.assertAlmostEqual(result["valuation"]["price"], expected, places=8)
        self.assertEqual(result["overall_status"], "pass")

    def test_normal_put_reference(self):
        "正常案例2：看跌价格与独立程序一致，股价下跌后价值上升。"
        result = analyze(dict(self.raw, option_type="put"))
        self.assertAlmostEqual(result["valuation"]["price"], reference_price(100, 105, .5, .02, .25, "put"), places=8)
        self.assertGreater(result["scenarios"][0]["price"], result["valuation"]["price"])

    def test_missing_parameters(self):
        "信息缺失：同时列出缺少的期限和波动率，停止计算。"
        del self.raw["maturity"]
        self.raw["volatility"] = ""
        with self.assertRaises(InputError) as caught:
            analyze(self.raw)
        self.assertEqual(caught.exception.kind, "missing_fields")
        self.assertEqual(set(caught.exception.fields), {"maturity", "volatility"})

    def test_negative_volatility(self):
        "异常输入：负波动率必须拒绝。"
        with self.assertRaises(InputError):
            analyze(dict(self.raw, volatility=-25))

    def test_wrong_units(self):
        "异常单位：未知期限单位和带百分号的数值不能静默解释。"
        for changes in ({"maturity_unit": "months"}, {"volatility": "25%"}, {"rate_unit": "unknown"}):
            with self.subTest(changes=changes), self.assertRaises(InputError):
                analyze(dict(self.raw, **changes))

    def test_unit_equivalence(self):
        "单位换算：182.5天与半年、百分数与小数应得到相同价格。"
        expected = analyze(self.raw)["valuation"]["price"]
        actual = analyze(dict(self.raw, maturity=182.5, maturity_unit="days", rate=.02,
                              rate_unit="decimal", volatility=.25, volatility_unit="decimal"))
        self.assertAlmostEqual(actual["valuation"]["price"], expected, places=10)

    def test_near_expiry(self):
        "边界案例：近到期平值价格有限、非负，Greeks可计算。"
        result = analyze(dict(self.raw, strike=100, maturity=.001, maturity_unit="days"))
        self.assertGreaterEqual(result["valuation"]["price"], 0)
        self.assertTrue(all(math.isfinite(v) for v in result["valuation"]["greeks"].values()))

    def test_expiry_payoffs(self):
        "到期边界：按内在价值计算，Greeks标为不适用。"
        for kind, expected in (("call", 0), ("put", 5)):
            result = analyze(dict(self.raw, maturity=0, option_type=kind))
            self.assertEqual(result["valuation"]["price"], expected)
            self.assertTrue(all(v is None for v in result["valuation"]["greeks"].values()))
            self.assertEqual(result["cross_validation"]["status"], "skipped")

    def test_zero_volatility(self):
        "零波动率：使用确定性贴现收益，不除零、不伪造Greeks。"
        result = analyze(dict(self.raw, volatility=0, option_type="put"))
        self.assertAlmostEqual(result["valuation"]["price"], max(105 * math.exp(-.01) - 100, 0), places=10)
        self.assertTrue(all(v is None for v in result["valuation"]["greeks"].values()))

    def test_american_unsupported(self):
        "超出范围：美式期权明确拒绝，不能冒充欧式结果。"
        with self.assertRaises(InputError) as caught:
            analyze(dict(self.raw, exercise_style="american"))
        self.assertEqual(caught.exception.kind, "unsupported")

    def test_dividends_unsupported(self):
        "超出范围：非零股息不能静默忽略。"
        with self.assertRaises(InputError) as caught:
            analyze(dict(self.raw, dividend_yield=2))
        self.assertEqual(caught.exception.kind, "unsupported")

    def test_nonfinite_and_invalid_numbers(self):
        "信任边界：拒绝NaN、无穷、布尔、数组和非数字。"
        for value in (float("nan"), float("inf"), True, [], "hello"):
            with self.subTest(value=str(value)), self.assertRaises(InputError):
                analyze(dict(self.raw, spot=value))

    def test_nonpositive_spot_and_strike(self):
        "输入检查：非正现价、非正执行价及负期限必须拒绝。"
        for field, value in (("spot", 0), ("strike", -1), ("maturity", -1)):
            with self.subTest(field=field), self.assertRaises(InputError):
                analyze(dict(self.raw, **{field: value}))

    def test_negative_rate(self):
        "负利率：合法负利率可以定价，平价和边界仍成立。"
        result = analyze(dict(self.raw, rate=-2))
        self.assertTrue(all(c["status"] == "pass" for c in result["checks"]))

    def test_scenarios_reference(self):
        "情景核验：股价90元和波动率40%的结果与独立程序一致。"
        result = analyze(self.raw)
        for item, s, v in ((result["scenarios"][0], 90, .25), (result["scenarios"][1], 100, .4)):
            self.assertAlmostEqual(item["price"], reference_price(s, 105, .5, .02, v), places=8)

    def test_volatility_decrease_scenario(self):
        "情景口径：原波动率高于40%时，设为40%应降低期权价值。"
        result = analyze(dict(self.raw, volatility=80))
        self.assertLess(result["scenarios"][1]["price"], result["valuation"]["price"])
        self.assertEqual(result["checks"][3]["status"], "pass")

    def test_zero_base_percent_change(self):
        "零基准价格：变化百分比标为不适用，不输出无穷。"
        result = analyze(dict(self.raw, volatility=0))
        self.assertEqual(result["valuation"]["price"], 0)
        self.assertIsNone(result["scenarios"][1]["change_pct"])

    def test_parity_and_bounds(self):
        "金融关系：多组参数满足平价与两类期权价格边界。"
        for s in (50, 100, 160):
            for kind in ("call", "put"):
                result = analyze(dict(self.raw, spot=s, option_type=kind))
                self.assertEqual(result["checks"][1]["status"], "pass")
                self.assertEqual(result["checks"][2]["status"], "pass")

    def test_all_greeks_finite_difference(self):
        "五项Greeks：看涨、看跌均与中心差分一致，单位按百分点及天换算。"
        for kind in ("call", "put"):
            params = normalize(dict(self.raw, option_type=kind))
            result = valuation(params)
            def value(**changes):
                return valuation(dict(params, **changes))["price"]
            ds, dv, dr, dt = .01, .0001, .0001, .00001
            differences = {
                "delta": (value(spot=100 + ds) - value(spot=100 - ds)) / (2 * ds),
                "gamma": (value(spot=100 + ds) - 2 * result["price"] + value(spot=100 - ds)) / ds ** 2,
                "vega_per_1pct": (value(volatility=.25 + dv) - value(volatility=.25 - dv)) / (2 * dv * 100),
                "rho_per_1pct": (value(rate=.02 + dr) - value(rate=.02 - dr)) / (2 * dr * 100),
                "theta_per_day": (value(maturity=.5 - dt) - value(maturity=.5 + dt)) / (2 * dt * 365),
            }
            for name, actual in differences.items():
                with self.subTest(kind=kind, greek=name):
                    self.assertAlmostEqual(result["greeks"][name], actual, delta=2e-6)

    def test_crr_reference(self):
        "独立方法：1000步CRR看涨与看跌价格均接近积分参考答案。"
        for kind in ("call", "put"):
            tree = crr_price(100, 105, .5, .02, .25, kind, 1000)
            self.assertLess(abs(tree - reference_price(100, 105, .5, .02, .25, kind)), .01)

    def test_deep_otm_put_delta(self):
        "尾部精度：深度虚值看跌Delta保留负号和非零尾部，并与价格差分一致。"
        params = normalize(dict(self.raw, spot=500, strike=100, option_type="put"))
        result = valuation(params)
        step = .01
        difference = (valuation(dict(params, spot=500 + step))["price"]
                      - valuation(dict(params, spot=500 - step))["price"]) / (2 * step)
        delta = result["greeks"]["delta"]
        self.assertLess(delta, 0)
        self.assertTrue(math.isclose(delta, difference, rel_tol=1e-5, abs_tol=0), (delta, difference))

    def test_crr_invalid_probability_not_pass(self):
        "交叉验证失败处理：极低波动下无效CRR概率必须标为未验证。"
        result = analyze(dict(self.raw, volatility=.00001, rate=10))
        self.assertEqual(result["cross_validation"]["status"], "skipped")
        self.assertEqual(result["overall_status"], "partial")

    def test_input_not_mutated(self):
        "参数追溯：计算和情景分析不能修改原始输入。"
        original = copy.deepcopy(self.raw)
        analyze(self.raw)
        self.assertEqual(self.raw, original)

    def test_high_magnitude_rejected(self):
        "数值极端：过大利率期限组合拒绝输出，不输出NaN或无穷。"
        with self.assertRaises(InputError):
            analyze(dict(self.raw, rate=100000000, maturity=10000))

    def test_custom_scenarios_independent_reference(self):
        "自定义冲击：看涨和看跌的股价、波动率、利率情景均与独立参考一致。"
        settings = {"spot_change_pct": 15, "volatility_target_pct": 18, "rate_shift_bp": -150}
        for kind in ("call", "put"):
            result = analyze(dict(self.raw, option_type=kind, scenario=settings))
            for row, s, v, r in ((result["scenarios"][0], 115, .25, .02),
                                  (result["scenarios"][1], 100, .18, .02),
                                  (result["scenarios"][2], 100, .25, .005)):
                self.assertAlmostEqual(row["price"], reference_price(s, 105, .5, r, v, kind), places=8)
            self.assertEqual(result["checks"][3]["status"], "pass")

    def test_scenarios_do_not_chain(self):
        "基准冻结：情景不累加，波动率冲击不沿用股价冲击，原始输入保持不变。"
        raw = dict(self.raw, scenario={"spot_change_pct": -20, "volatility_target_pct": 35, "rate_shift_bp": 50})
        original = copy.deepcopy(raw)
        result = analyze(raw)
        self.assertEqual(raw, original)
        self.assertEqual(result["parameters"]["spot"], 100)
        self.assertEqual(result["scenarios"][0]["parameters"]["volatility"], .25)
        self.assertEqual(result["scenarios"][1]["parameters"]["spot"], 100)
        self.assertEqual(result["scenarios"][2]["parameters"]["spot"], 100)
        self.assertEqual(result["scenarios"][2]["parameters"]["volatility"], .25)

    def test_scenario_invalid_inputs(self):
        "情景输入：拒绝归零股价、负目标波动率、未知字段、空值及非有限冲击。"
        cases = [{"spot_change_pct": -100}, {"spot_change_pct": -101},
                 {"volatility_target_pct": -1}, {"rate_shift_bp": "inf"},
                 {"spot_change_pct": True}, {"volatility_target_pct": ""},
                 {"unknown": 10}, None]
        for settings in cases:
            with self.subTest(settings=settings), self.assertRaises(InputError):
                analyze(dict(self.raw, scenario=settings))

    def test_zero_shocks(self):
        "零冲击：三个情景价格不变、所有近似误差为零。"
        result = analyze(dict(self.raw, scenario={"spot_change_pct": 0, "volatility_target_pct": 25, "rate_shift_bp": 0}))
        for row in result["scenarios"]:
            self.assertAlmostEqual(row["price_change"], 0, places=12)
        for row in result["approximation_comparison"]["rows"]:
            self.assertAlmostEqual(row["absolute_error"], 0, places=12)

    def test_approximations_against_reference(self):
        "教学近似：Delta、Delta+Gamma、Vega与Rho的误差按独立重定价变化核算。"
        result = analyze(self.raw)
        rows = result["approximation_comparison"]["rows"]
        expected_changes = [reference_price(90, 105, .5, .02, .25) - reference_price(100, 105, .5, .02, .25),
                            reference_price(100, 105, .5, .02, .4) - reference_price(100, 105, .5, .02, .25),
                            reference_price(100, 105, .5, .03, .25) - reference_price(100, 105, .5, .02, .25)]
        for row, index in zip(rows, (0, 0, 0, 1, 2)):
            self.assertAlmostEqual(row["actual_change"], expected_changes[index], places=8)
            self.assertAlmostEqual(row["absolute_error"], abs(row["estimated_change"] - expected_changes[index]), places=8)
        self.assertAlmostEqual(rows[0]["estimated_change"], -4.478710581892643, places=8)
        self.assertAlmostEqual(rows[1]["estimated_change"], -3.35997820236579, places=8)
        self.assertLess(rows[1]["absolute_error"], rows[0]["absolute_error"])

    def test_approximation_not_clipped(self):
        "近似局限：大幅冲击下负的近似价格保留，完整模型价格仍合法。"
        result = analyze(dict(self.raw, scenario={"spot_change_pct": -90}))
        self.assertLess(result["approximation_comparison"]["rows"][0]["estimated_price"], 0)
        self.assertGreaterEqual(result["scenarios"][0]["price"], 0)

    def test_degenerate_approximations(self):
        "退化情形：到期或零波动率时近似标不适用，完整重新定价仍有效。"
        for updates in ({"maturity": 0}, {"volatility": 0}):
            result = analyze(dict(self.raw, **updates))
            rows = result["approximation_comparison"]["rows"]
            self.assertIsNone(rows[0]["estimated_change"])
            self.assertIsNone(rows[1]["estimated_change"])
            self.assertIsNone(rows[3]["estimated_change"])
            self.assertIsNone(rows[4]["estimated_change"])
            self.assertIsNotNone(rows[2]["estimated_change"])

    def test_curve_covers_custom_shock(self):
        "曲线范围：包含大幅股价情景并保留精确的当前现价点。"
        result = analyze(dict(self.raw, scenario={"spot_change_pct": -70}))
        points = result["curve"]
        self.assertLessEqual(points[0]["spot"], result["scenarios"][0]["changed_value"])
        self.assertTrue(any(row["spot"] == 100 for row in points))

    def test_report_trace_and_escaping(self):
        "报告导出：包含同次计算记录和数值，原始输入中的HTML被转义。"
        raw = dict(self.raw, note="<script>alert('x')</script>")
        record = {"request_id": "123456abcdef", "timestamp": "2026-12-10T12:00:00+08:00", "raw_input": raw, "result": analyze(raw)}
        output = render_report(record)
        self.assertIn("123456abcdef", output)
        self.assertIn("5.37662059", output)
        self.assertIn("4.47871058", output)
        self.assertIn("@media print", output)
        self.assertIn("window.print()", output)
        self.assertIn(html.escape("<script>"), output)
        self.assertNotIn("<script>alert", output)
        self.assertIn("未找到本地计算测试报告", output)

    def test_report_stale_test_results(self):
        "报告版本：历史测试不能冒充本次计算代码的验证结果。"
        record = {"request_id": "123456abcdef", "timestamp": "2026-12-10T12:00:00+08:00", "raw_input": self.raw, "result": analyze(self.raw)}
        old = {"passed": 1, "total": 1, "timestamp": "历史时间", "engine_version": "old"}
        self.assertIn("尚未确认与本次计算代码一致", render_report(record, old))
        current = dict(old, engine_version=record["result"]["engine_version"])
        self.assertIn("测试报告对应本次计算代码", render_report(record, current))


class RecordingResult(unittest.TestResult):
    def __init__(self):
        super().__init__()
        self.rows = []

    def record(self, test, status, detail=""):
        self.rows.append({"id": test.id().split(".")[-1], "description": test.shortDescription() or test.id(),
                          "status": status, "detail": detail})

    def addSuccess(self, test):
        super().addSuccess(test)
        self.record(test, "pass")

    def addFailure(self, test, error):
        super().addFailure(test, error)
        self.record(test, "fail", self.failures[-1][1])

    def addError(self, test, error):
        super().addError(test, error)
        self.record(test, "fail", self.errors[-1][1])

    def addSubTest(self, test, subtest, error):
        super().addSubTest(test, subtest, error)
        if error:
            self.record(subtest, "fail", self._exc_info_to_string(error, test))


def run_tests(save=True):
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(FinancialTests)
    result = RecordingResult()
    suite.run(result)
    report = {
        "timestamp": datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=8))).isoformat(timespec="seconds"),
        "scope": "本地计算与确定性流程；未验证大模型追问、真实工具调用或解释质量。",
        "total": result.testsRun, "passed": sum(row["status"] == "pass" for row in result.rows),
        "failed": len(result.failures) + len(result.errors), "success": result.wasSuccessful(),
        "cases": result.rows, "independent_reference": reference_answers(),
        "ai_enabled": False, "coze_requests": 0,
        "engine_version": source_fingerprint(), "matches_current_code": True,
    }
    if save:
        pathlib.Path(__file__).with_name("test_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


if __name__ == "__main__":
    report = run_tests()
    for item in report["cases"]:
        print(f"[{item['status'].upper()}] {item['description']}")
        if item["detail"]:
            print(item["detail"])
    print(f"\n{report['passed']}/{report['total']} passed; report: test_report.json")
    raise SystemExit(0 if report["success"] else 1)
