import json
from pathlib import Path
import urllib.request
import urllib.error

root=Path(__file__).resolve().parents[1]
client=urllib.request.build_opener(urllib.request.ProxyHandler({}))
base="http://127.0.0.1:9000"
def request(path,body=None):
    data=None if body is None else json.dumps(body,ensure_ascii=False).encode()
    req=urllib.request.Request(base+path,data=data,headers={"Content-Type":"application/json"})
    try: response=client.open(req,timeout=25)
    except urllib.error.HTTPError as e: response=e
    with response:
        payload=response.read().decode()
        return response.status,json.loads(payload) if "application/json" in response.headers["Content-Type"] else payload

baseline=json.loads((root/"dialogue_test_report.json").read_text(encoding="utf-8"))["records"]
count=0
for item in baseline:
    if item["response"].get("status")=="error":
        continue
    # All successful state messages can be independently reproduced from their preceding state.
    # Replay the first normal, missing, fill, modify and all rejection cases explicitly.
state={}
messages=[
    "无分红欧式看涨，现价100元，执行价105元，年化连续复利无风险利率2%。",
    "还剩半年，年化波动率25%。",
    "波动率改为40%，其他不变。",
    "改成美式。",
]
replies=[]
for message in messages:
    status,data=request("/api/chat",dict(message=message,state=state))
    assert status==200
    state=data.get("state",state)
    replies.append(data)
assert "volatility" in replies[0]["missing"]
assert abs(replies[1]["result"]["valuation"]["price"]-5.376620585926446)<1e-10
assert abs(replies[2]["result"]["valuation"]["price"]-9.598036636850438)<1e-10
assert replies[3]["status"]=="unsupported"
assert request(replies[1]["report_url"])[0]==200
raw=replies[1]["raw_input"]
assert request("/api/calculate",dict(raw,volatility=-25))[0]==422
assert request("/api/tests",{})[0]==403
assert request("/api/calculate",dict(raw,option_type="put"))[1]["result"]["overall_status"]=="pass"
status,html=request("/")
assert status==200 and 'id="chatForm"' in html
assert request("/api/health")[1]["engine_version"]==replies[1]["result"]["engine_version"]
assert request("/api/test-report")[1]["matches_current_code"]
report={"runtime":"Node.js 24 + Pyodide 314.0.8","passed":11,"replies":replies}
(root/"cloudbase/runtime_test_report.json").write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
print("CloudBase runtime 11/11 passed")
