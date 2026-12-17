"""仅绑定本机的教学验证服务；无外部请求、无模型调用。"""

import argparse
import datetime
import json
import pathlib
import re
import sys
import threading
import uuid
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

from engine import InputError, analyze, source_fingerprint
from reference import reference_answers
from report import render_report
from test_engine import run_tests
from dialogue import prepare, explain

ROOT = pathlib.Path(__file__).resolve().parent
LOG_LOCK = threading.Lock()
TEST_LOCK = threading.Lock()
TZ = datetime.timezone(datetime.timedelta(hours=8))
APP_ID = "option-lab-local-v2"


def timestamp():
    return datetime.datetime.now(TZ).isoformat(timespec="seconds")


def write_record(record):
    with LOG_LOCK:
        directory = ROOT / "records"
        directory.mkdir(exist_ok=True)
        destination = directory / (datetime.datetime.now(TZ).strftime("%Y-%m-%d") + ".jsonl")
        with destination.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(record, ensure_ascii=False, allow_nan=False) + "\n")


def reject_constant(value):
    raise ValueError("JSON 不允许 NaN 或 Infinity。")


def load_json(name):
    try:
        return json.loads((ROOT / name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def find_record(identifier):
    if not re.fullmatch(r"[0-9a-f]{12}", identifier):
        return None
    with LOG_LOCK:
        for file in sorted((ROOT / "records").glob("*.jsonl"), reverse=True):
            for line in reversed(file.read_text(encoding="utf-8").splitlines()):
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if row.get("request_id") == identifier:
                    return row
    return None


class Handler(BaseHTTPRequestHandler):
    server_version = "OptionLab/1.0"

    def send_bytes(self, status, data, content_type):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'")
        self.end_headers()
        self.wfile.write(data)

    def send_json(self, status, body):
        self.send_bytes(status, json.dumps(body, ensure_ascii=False, allow_nan=False).encode("utf-8"), "application/json; charset=utf-8")

    def do_GET(self):
        path = urlsplit(self.path).path
        if path == "/":
            self.send_bytes(200, (ROOT / "web" / "index.html").read_bytes(), "text/html; charset=utf-8")
        elif path == "/api/health":
            self.send_json(200, {"app": APP_ID, "python": sys.version.split()[0], "ai_enabled": False,
                                 "coze_requests": 0, "engine_version": source_fingerprint()})
        elif path == "/api/reference":
            self.send_json(200, {"answers": reference_answers()})
        elif path == "/api/test-report":
            report = load_json("test_report.json")
            if report:
                report["matches_current_code"] = report.get("engine_version") == source_fingerprint()
                self.send_json(200, report)
            else:
                self.send_json(404, {"message": "尚未运行测试。"})
        elif path.startswith("/report/"):
            record = find_record(path.removeprefix("/report/"))
            if not record or record.get("status") != "success":
                self.send_json(404, {"message": "未找到成功的计算记录，请先计算。"})
            elif "approximation_comparison" not in record["result"]:
                self.send_json(409, {"message": "历史记录不含新版分析，请使用新版程序重新计算后导出。"})
            else:
                output = render_report(record, load_json("test_report.json"), load_json("acceptance_report.json"))
                self.send_bytes(200, output.encode("utf-8"), "text/html; charset=utf-8")
        elif path == "/favicon.ico":
            self.send_bytes(204, b"", "image/x-icon")
        else:
            self.send_json(404, {"message": "没有此页面或接口。"})

    def read_body(self):
        origin = self.headers.get("Origin")
        if origin and origin != f"http://{self.headers.get('Host')}":
            raise InputError("只接受本机同源页面的请求。", kind="bad_request")
        if self.headers.get_content_type() != "application/json":
            raise InputError("请求必须使用 application/json。", kind="bad_request")
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            raise InputError("无效的请求长度。", kind="bad_request") from None
        if not 0 < length <= 65536:
            raise InputError("请求为空或超过64KB。", kind="bad_request")
        try:
            data = json.loads(self.rfile.read(length).decode("utf-8"), parse_constant=reject_constant)
        except (ValueError, UnicodeError, RecursionError):
            raise InputError("无法解析 JSON；不能包含NaN或Infinity。", kind="bad_request") from None
        if not isinstance(data, dict):
            raise InputError("请求必须是 JSON 对象。", kind="bad_request")
        return data

    def do_POST(self):
        path = urlsplit(self.path).path
        if path not in ("/api/calculate", "/api/tests", "/api/chat"):
            self.send_json(404, {"message": "没有此接口。"})
            return
        request_id = uuid.uuid4().hex[:12]
        raw = None
        try:
            raw = self.read_body()
            dialogue_state = None
            if path == "/api/chat":
                if not isinstance(raw.get("state", {}), dict):
                    raise InputError("对话状态格式无效。", kind="bad_request")
                decision = prepare(raw.get("message"), raw.get("state", {}))
                dialogue_state = decision["state"]
                if decision["status"] != "ready":
                    write_record({"request_id": request_id, "timestamp": timestamp(),
                                  "source": "rule_based_dialogue", "dialogue": raw, "status": decision["status"]})
                    self.send_json(200, decision)
                    return
                utterance = raw["message"]
                raw = decision["parameters"]
            if path == "/api/tests":
                if not TEST_LOCK.acquire(blocking=False):
                    self.send_json(409, {"message": "已有测试在运行，请稍候。"})
                    return
                try:
                    self.send_json(200, run_tests())
                finally:
                    TEST_LOCK.release()
                return
            result = analyze(raw)
            record = {"request_id": request_id, "timestamp": timestamp(), "status": "success",
                      "source": "local_python", "raw_input": raw, "result": result}
            write_record(record)
            if dialogue_state is not None:
                record["state"] = dialogue_state
                record["message"] = explain(record)
                record["report_url"] = "/report/" + request_id
                write_record({"request_id": uuid.uuid4().hex[:12], "timestamp": timestamp(),
                              "source": "rule_based_dialogue", "status": "tool_called",
                              "message": utterance, "tool_request_id": request_id, "state": dialogue_state})
            self.send_json(200, record)
        except InputError as error:
            record = {"request_id": request_id, "timestamp": timestamp(), "status": "rejected",
                      "kind": error.kind, "message": error.message, "fields": error.fields,
                      "raw_input": raw, "ai_enabled": False}
            try:
                write_record(record)
            except OSError:
                record["log_warning"] = "本次错误记录无法写入磁盘。"
            self.send_json(400 if error.kind == "bad_request" else 422, record)
        except OSError:
            self.send_json(500, {"status": "error", "request_id": request_id,
                                 "message": "本地文件读写失败，未能保存可追溯记录；本次不返回计算结果。"})
        except Exception:
            self.send_json(500, {"status": "error", "request_id": request_id,
                                 "message": "本地程序出现未预期错误，未生成替代价格；请查看终端日志。"})
            import traceback
            traceback.print_exc()


def main():
    parser = argparse.ArgumentParser(description="本地期权验证实验室，不调用任何AI或外部API。")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--open", action="store_true", help="启动后打开本地浏览器")
    args = parser.parse_args()
    server = None
    for port in range(args.port, min(args.port + 11, 65536)):
        try:
            server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
            break
        except OSError as error:
            if error.errno not in (48, 98, 10048):
                raise
    if server is None:
        raise SystemExit("所选端口及后续10个端口均不可用，请使用 --port 指定其他端口。")
    server.daemon_threads = True
    url = f"http://127.0.0.1:{server.server_port}"
    print(f"Option Lab: {url}\nLocal Python only. No model API or Coze requests.\nPress Ctrl+C to stop.", flush=True)
    if args.open:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
