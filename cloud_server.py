"""容器部署入口，复用计算服务。当前版本提供计算与核验，未提供在线对话。"""

import json
import os
import threading
from http.server import ThreadingHTTPServer
from urllib.parse import urlsplit

from app import Handler, reject_constant
from engine import InputError

CALCULATIONS = threading.BoundedSemaphore(2)


class CloudHandler(Handler):
    def setup(self):
        super().setup()
        self.connection.settimeout(20)

    def read_body(self):
        origin = self.headers.get("Origin")
        expected = os.environ.get("PUBLIC_ORIGIN", "").rstrip("/")
        if origin:
            if expected:
                allowed = origin == expected
            else:
                parsed = urlsplit(origin)
                allowed = parsed.scheme in ("http", "https") and parsed.netloc == self.headers.get("Host")
            if not allowed:
                raise InputError("只接受同源页面请求。", kind="bad_request")
        if self.headers.get_content_type() != "application/json":
            raise InputError("请求必须使用 application/json。", kind="bad_request")
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 65536:
                raise ValueError()
            raw = json.loads(self.rfile.read(length).decode("utf-8"), parse_constant=reject_constant)
            if not isinstance(raw, dict):
                raise ValueError()
            return raw
        except (ValueError, UnicodeError, RecursionError):
            raise InputError("请求格式无效或超过64KB。", kind="bad_request") from None

    def do_POST(self):
        if urlsplit(self.path).path not in ("/api/calculate", "/api/chat"):
            self.send_json(403, {"message": "在线部署只提供计算接口，完整测试请在本地运行。"})
            return
        if not CALCULATIONS.acquire(blocking=False):
            self.send_json(429, {"message": "计算服务繁忙，请稍后重试。"})
            return
        try:
            super().do_POST()
        finally:
            CALCULATIONS.release()


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8080"))
    server = ThreadingHTTPServer(("0.0.0.0", port), CloudHandler)
    server.daemon_threads = True
    print(f"Option Lab calculation server on port {port}", flush=True)
    server.serve_forever()
