"""由已保存的真实计算记录生成可离线保存、可打印的HTML报告。"""

import html
import json

from reference import reference_answers


def escape(value):
    return html.escape(str(value), quote=True)


def format_number(value, digits=8):
    if value is None:
        return "不适用"
    if value != 0 and abs(value) < 10 ** -digits:
        return f"{value:.4e}"
    return f"{value:,.{digits}f}"


def table(headers, rows):
    head = "".join(f"<th>{escape(item)}</th>" for item in headers)
    body = "".join("<tr>" + "".join(f"<td>{escape(item)}</td>" for item in row) + "</tr>" for row in rows)
    return f"<div class='table-wrap'><table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>"


def render_report(record, test_report=None, acceptance=None):
    result = record["result"]
    params, value = result["parameters"], result["valuation"]
    kind = "欧式看涨" if params["option_type"] == "call" else "欧式看跌"
    status_names = {"pass": "通过", "fail": "未通过", "skipped": "未验证", "partial": "部分未验证"}
    overall = status_names[result["overall_status"]]
    greek_names = {"delta": "Delta Δ", "gamma": "Gamma Γ", "vega_per_1pct": "Vega ν",
                   "theta_per_day": "Theta Θ", "rho_per_1pct": "Rho ρ"}
    sections = [
        "<h2>1. 参数、模型与口径</h2>",
        table(["参数", "标准化值", "单位或约定"], [
            ["期权类型", kind, "欧式到期行权、无分红"],
            ["股票现价 S", format_number(params["spot"]), "元/单位标的"],
            ["执行价 K", format_number(params["strike"]), "元/单位标的"],
            ["剩余期限 T", format_number(params["maturity"]), "年；天数按ACT/365换算"],
            ["无风险利率 r", format_number(params["rate"] * 100, 6) + "%", "年化连续复利"],
            ["波动率 σ", format_number(params["volatility"] * 100, 6) + "%", "年化"],
        ]),
        f"<p>{escape(result['data_source'])} 价格不含合约乘数、费用或买卖价差。</p>",
        "<p>模型假设：股价服从几何布朗运动，利率及波动率恒定，可连续对冲且市场无摩擦。不适用于美式、分红或路径依赖产品。</p>",
        "<h2>2. 公式与代入过程</h2>",
        "<pre>" + escape("\n".join((key + " = " + text) if key in ("d1", "d2") else text
                                   for key, text in result["formulas"].items())) + "</pre>",
    ]
    if value["d1"] is None:
        sections.append(f"<p>{escape(value['boundary_note'])}</p>")
    else:
        s, k, t, r, v = (format_number(params[key]) for key in ("spot", "strike", "maturity", "rate", "volatility"))
        d1, d2 = format_number(value["d1"]), format_number(value["d2"])
        substitution = f"d1 = [ln({s}/{k}) + ({r}+{v}²/2)×{t}] / ({v}×√{t}) = {d1}\n"
        substitution += f"d2 = {d1} − {v}×√{t} = {d2}\n"
        if params["option_type"] == "call":
            substitution += f"C = {s}×Φ({d1}) − {k}×exp(−{r}×{t})×Φ({d2})"
        else:
            substitution += f"P = {k}×exp(−{r}×{t})×Φ(−({d2})) − {s}×Φ(−({d1}))"
        substitution += f"\n理论价格 = {format_number(value['price'])} 元/单位标的"
        sections.append("<pre>" + escape(substitution) + "</pre>")
    sections += [
        "<h2>3. 价格与敏感性</h2>",
        f"<p class='price'>{escape(kind)}期权价格：{format_number(value['price'])} 元</p>",
        table(["指标", "数值", "单位"], [[greek_names[key], format_number(number), value["greek_units"][key]] for key, number in value["greeks"].items()]),
        "<h2>4. 单因素情景重新定价</h2>",
        "<p>三个情景各自与同一基准比较，每次只改变一个参数，不把前一个冲击累加至后一个情景。1 bp = 0.01个百分点。</p>",
        table(["情景", "情景价格（元）", "价格变化（元）", "变化比例"], [
            [item["title"], format_number(item["price"]), format_number(item["price_change"]),
             "基准价格过小，不适用" if item["change_pct"] is None else format_number(item["change_pct"], 4) + "%"]
            for item in result["scenarios"]]),
        "<h2>5. 局部近似与完整重新定价</h2>",
        table(["冲击", "方法", "估计变化（元）", "重定价变化（元）", "绝对误差（元）"], [
            [row["scenario"], row["method"], format_number(row["estimated_change"]),
             format_number(row["actual_change"]), format_number(row["absolute_error"])]
            for row in result["approximation_comparison"]["rows"]]),
        "<pre>" + escape("\n".join(dict.fromkeys(row["formula"] for row in result["approximation_comparison"]["rows"]))) + "</pre>",
        "<p>" + escape(result["approximation_comparison"]["note"]) + "</p>",
        "<p>" + escape(result["approximation_comparison"]["caveat"]) + "</p>",
        "<h2>6. 结果核查</h2>",
        table(["检查", "状态", "依据"], [[row["name"], status_names[row["status"]], row["detail"]] for row in result["checks"]]),
        table(["CRR步数", "价格（元）", "绝对误差（元）"], [[row["steps"], format_number(row["price"]), format_number(row["absolute_error"])]
                                                            for row in result["cross_validation"]["rows"]]),
        "<p>平价属于内部一致性检查。二叉树属于另一种定价方法；不同步数的误差不保证单调下降。未验证不等于通过。</p>",
        "<h2>7. 独立参考与本地测试</h2>",
        "<p>以下是固定课程案例的独立参考答案，使用独立程序和4096分段Simpson积分计算正态概率；它们不自动构成本次任意输入的独立验证。</p>",
        table(["固定案例", "参考价格（元）"], [[row["case"], format_number(row["reference_price"])] for row in reference_answers()]),
    ]
    if test_report:
        matched = test_report.get("engine_version") == result.get("engine_version") and bool(result.get("engine_version"))
        sections.append(f"<p>计算测试：{escape(test_report['passed'])}/{escape(test_report['total'])} 项通过；测试时间：{escape(test_report['timestamp'])}。"
                        + ("测试报告对应本次计算代码。" if matched else "此为历史测试报告，尚未确认与本次计算代码一致，需重新测试。") + "</p>")
    else:
        sections.append("<p>未找到本地计算测试报告，测试状态未验证。</p>")
    if acceptance:
        sections.append("<p>下表来自已记录的本地HTTP课程验收，非AI对话验收。时间：" + escape(acceptance["timestamp"]) + "。</p>")
        sections.append(table(["案例类型", "输入或任务", "状态", "记录ID"], [
            [row["category"], row["description"], status_names[row["status"]], row["actual_response"].get("request_id", "无")]
            for row in acceptance["acceptance_cases"]]))
    sections += [
        "<h2>8. 金融解释与待验收内容</h2>",
        "".join("<p>" + escape(text) + "</p>" for text in result["interpretation"]),
        "<p><strong>规则编程实现：</strong>网页可按已实现的中文规则追问与修改参数，数值由 Python 计算。未接入大模型，规则对话验收与模型验收分别记录。超出规则的请求需明确参数或使用表单。</p>",
        "<h2>9. 复现记录</h2>",
        f"<p>记录ID：{escape(record['request_id'])}<br>计算时间：{escape(record['timestamp'])}<br>计算代码指纹：{escape(result.get('engine_version', '历史记录未提供'))}<br>运行方式：本机Python；扣子及模型API请求为0。</p>",
        "<p>复现步骤：使用本项目相同计算代码，将以下原始输入提交至本地 /api/calculate；可下载JSON调用记录查看完整输出。</p>",
        "<pre>" + escape(json.dumps(record["raw_input"], ensure_ascii=False, indent=2)) + "</pre>",
    ]
    return """<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>期权定价与风险分析报告</title><style>
*{box-sizing:border-box}body{margin:0;background:#eef3f2;color:#173b40;font:14px/1.7 'Microsoft YaHei',system-ui,sans-serif}.sheet{max-width:940px;margin:30px auto;background:white;padding:40px 46px;border:1px solid #d9e4e1;border-radius:12px}h1{font-size:27px;margin:0 0 8px}h2{font-size:18px;border-bottom:1px solid #dbe5e2;padding-bottom:6px;margin:27px 0 12px;break-after:avoid}.meta{font-size:12px;color:#6a8183}.banner{padding:12px 15px;background:#edf6f1;border-left:4px solid #178076;margin:18px 0}.price{font-size:19px;font-weight:bold}table{width:100%;border-collapse:collapse;font-size:12px;table-layout:auto}th,td{padding:9px 10px;border:1px solid #dce5e2;vertical-align:top;overflow-wrap:anywhere}th{background:#f1f6f3;text-align:left}pre{font:12px/1.65 Consolas,'Microsoft YaHei',monospace;background:#f5f8f6;padding:13px;white-space:pre-wrap;overflow-wrap:anywhere;border:1px solid #e1e9e5}.toolbar{max-width:940px;margin:22px auto 0;display:flex;gap:15px;align-items:center;color:#617a7a;font-size:12px}.toolbar button{background:#087e80;border:0;border-radius:8px;color:white;padding:10px 18px;font:inherit;cursor:pointer}.toolbar button:focus-visible{outline:3px solid #e9ae4c;outline-offset:3px}
@page{size:A4;margin:14mm}@media print{body{background:white;color:#172b30;font-size:10pt}.sheet{margin:0;padding:0;border:0;border-radius:0;max-width:none}.toolbar{display:none}h1{font-size:20pt}h2{font-size:13pt}table{font-size:9pt}th,td{padding:6px}thead{display:table-header-group}tr{break-inside:avoid}pre{font-size:8.5pt}p{orphans:3;widows:3}}
@media(max-width:640px){.sheet{margin:12px;padding:20px}.toolbar{margin:12px}.table-wrap{overflow:auto}table{min-width:480px}h1{font-size:22px}}
</style></head><body><div class="toolbar"><button type="button" onclick="window.print()">打印 / 另存为 PDF</button><span>也可直接保存本HTML文件；全部内容可离线查看。</span></div><article class="sheet"><h1>期权定价与风险分析报告</h1>""" + f"<p class='meta'>金融资产定价与风险管理课程 · {escape(kind)} · 记录 {escape(record['request_id'])}</p>" + \
        f"<div class='banner'>本地验证版 · 本次核查：{escape(overall)} · 尚未接入大模型</div>" + "".join(sections) + "</article></body></html>"
