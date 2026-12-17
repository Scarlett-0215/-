import json
import pathlib
import sys
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

root=pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root))
import app
from cloud_server import CloudHandler

server=ThreadingHTTPServer(("127.0.0.1",0),CloudHandler)
threading.Thread(target=server.serve_forever,daemon=True).start()
base=f"http://127.0.0.1:{server.server_port}"
client=urllib.request.build_opener(urllib.request.ProxyHandler({}))
records=[]
def turn(message,state=None):
    req=urllib.request.Request(base+"/api/chat",data=json.dumps(dict(message=message,state=state or {})).encode(),
                               headers={"Content-Type":"application/json","Origin":base})
    try:
        response=client.open(req,timeout=20)
    except urllib.error.HTTPError as error:
        response=error
    with response:
        data=json.loads(response.read())
    records.append(dict(input=message,response=data))
    return data
sample="无分红欧式看涨，现价100元，执行价105元，年化连续复利无风险利率2%，剩余半年，年化波动率25%。请计算。"
try:
    first=turn(sample)
    assert first["status"]=="success" and abs(first["result"]["valuation"]["price"]-5.376620585926446)<1e-10
    missing=turn("无分红欧式看涨，现价100元，执行价105元，年化连续复利无风险利率2%。")
    assert set(missing["missing"])=={"maturity","maturity_unit","volatility","volatility_unit"}
    filled=turn("还剩半年，年化波动率25%。",missing["state"])
    assert filled["result"]["valuation"]["price"]==first["result"]["valuation"]["price"]
    changed=turn("波动率改为40%，其他不变。",filled["state"])
    assert abs(changed["result"]["valuation"]["price"]-9.598036636850438)<1e-10
    assert {k:v for k,v in changed["raw_input"].items() if k!="volatility"}=={k:v for k,v in first["raw_input"].items() if k!="volatility"}
    put=turn("改为看跌，其他不变。",first["state"])
    assert abs(put["result"]["valuation"]["price"]-9.331853129589106)<1e-10
    assert turn("波动率改为-25%",first["state"])["kind"]=="invalid_input"
    assert turn("改成美式",first["state"])["status"]=="unsupported"
    ambiguous=turn("波动率改为25",first["state"])
    assert ambiguous["status"]=="need_input" and ambiguous["missing"]==["volatility_unit"]
    expiry=turn("已经到期，其他不变",first["state"])
    assert expiry["result"]["valuation"]["price"]==0 and expiry["result"]["overall_status"]=="partial"
    boundary=turn("剩余期限1天，其他不变",first["state"])
    assert boundary["status"]=="success"
    assert turn("买入股票好不好",first["state"])["status"]=="need_input"
    assert turn("清空参数")["status"]=="need_input"
    shocks=turn("股价下跌10%之后分析一下",first["state"])
    assert abs(shocks["result"]["scenarios"][0]["price"]-1.9954442877144025)<1e-10
    original=app.analyze
    def fail(raw):
        raise OSError("simulated unavailable")
    app.analyze=fail
    failure=turn(sample)
    assert failure["status"]=="error" and "result" not in failure
    app.analyze=original
    report={"implementation":"deterministic_rules","model_calls":0,"scope":"规则对话实际HTTP验收，非大模型验收","passed":len(records),"records":records}
    (root/"dialogue_test_report.json").write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
    print(f"Rule dialogue HTTP cases {len(records)}/{len(records)} passed")
finally:
    server.shutdown()
    server.server_close()
