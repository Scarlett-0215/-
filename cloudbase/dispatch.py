"""Node.js 云函数中的 Python 路由，金融逻辑复用原实现。"""
import datetime
import json
import uuid
from pathlib import Path
from engine import analyze, InputError, source_fingerprint
from dialogue import prepare, explain
from report import render_report
from reference import reference_answers

records = {}
ROOT = Path(__file__).resolve().parent
def load(name):
    return json.loads((ROOT/name).read_text(encoding="utf-8"))

def dispatch(method, path, body):
    result = {"code":200, "type":"application/json; charset=utf-8"}
    def finish(data, code=200, html=False):
        result.update(code=code, body=data)
        if html:
            result["type"]="text/html; charset=utf-8"
        return json.dumps(result,ensure_ascii=False,allow_nan=False)
    if method=="GET":
        if path=="/api/health":
            return finish(dict(app="option-lab-cloudbase",engine_version=source_fingerprint(),
                               dialogue_engine="deterministic_rules",ai_enabled=False))
        if path=="/api/test-report":
            report=load("test_report.json")
            report["matches_current_code"]=report["engine_version"]==source_fingerprint()
            return finish(report)
        if path=="/api/reference":
            return finish({"answers":reference_answers()})
        if path.startswith("/report/"):
            record=records.get(path.removeprefix("/report/"))
            if record:
                return finish(render_report(record,load("test_report.json"),load("acceptance_report.json")),html=True)
            return finish({"message":"本实例中未找到该记录，云函数重启或扩容后报告可能失效。请重新计算并下载记录。"},404)
        return finish({"message":"没有此页面。"},404)
    if path not in ("/api/calculate","/api/chat"):
        return finish({"message":"在线端仅提供计算与对话，本地可运行完整测试。"},403)
    state=None
    raw=None
    request_id=uuid.uuid4().hex[:12]
    stamp=datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=8))).isoformat(timespec="seconds")
    try:
        def reject(value):
            raise ValueError(value)
        raw=json.loads(body,parse_constant=reject)
        if not isinstance(raw,dict):
            raise ValueError()
        if path=="/api/chat":
            if not isinstance(raw.get("state",{}),dict):
                raise ValueError()
            decision=prepare(raw.get("message"),raw.get("state",{}))
            state=decision["state"]
            if decision["status"]!="ready":
                result["log"]={"request_id":request_id,"timestamp":stamp,"source":"rule_based_dialogue","dialogue":raw,"decision":decision}
                return finish(decision)
            dialogue_input=raw
            raw=decision["parameters"]
        output=analyze(raw)
        record={"request_id":request_id,"timestamp":stamp,"status":"success","source":"python_pyodide",
                "raw_input":raw,"result":output}
        records[request_id]=record
        if len(records)>200:
            del records[next(iter(records))]
        result["log"]=dict(record)
        if state is not None:
            result["log"]["dialogue"]=dialogue_input
            record=dict(record,state=state,message=explain(record),report_url="/report/"+request_id)
        return finish(record)
    except InputError as error:
        record=dict(request_id=request_id,timestamp=stamp,status="rejected",raw_input=raw,
                    kind=error.kind,message=error.message,fields=error.fields,ai_enabled=False)
        result["log"]=record
        return finish(record,422)
    except (ValueError,TypeError,RecursionError):
        return finish({"status":"error","message":"请求格式无效，本轮未计算。"},400)
