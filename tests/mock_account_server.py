# -*- coding: utf-8 -*-
"""本地 mock 账号服务：按 `docs/account-api.md` 的契约实现 5 个接口。

用途只有两个：软件侧联调（站点还没上线时自测）和回归测试。
它不是生产实现——token 是明文内存、没有过期清理、没有并发保护。

    python tests/mock_account_server.py            # 默认 127.0.0.1:8765
    python tests/mock_account_server.py 9000

模拟"用户在网站点允许"：
    浏览器或 curl 打开  http://127.0.0.1:8765/device?code=K7M3QD
    （也可以 POST /mock/approve {"user_code": "K7M3QD"}）
"""
from __future__ import annotations

import json
import random
import string
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

HOST = "127.0.0.1"
PORT = 8765

DEMO_USER = {"id": "u_demo", "name": "我马上就睡觉觉", "slug": "matoge",
             "email": "demo@texnavi.com"}

_LOCK = threading.Lock()
_DEVICES: dict[str, dict] = {}      # device_code -> {user_code, status, created}
_TOKENS: dict[str, dict] = {}       # access_token -> user


def _new_code(n: int) -> str:
    return "".join(random.choice(string.ascii_uppercase + string.digits)
                   for _ in range(n))


def _new_token() -> str:
    return "tok_" + _new_code(24)


def _approve(user_code: str) -> bool:
    """模拟用户在网站点「允许」：把同一 user_code 的等待记录标成已授权。"""
    with _LOCK:
        for info in _DEVICES.values():
            if info["user_code"].upper() == user_code.upper() and info["status"] == "pending":
                info["status"] = "approved"
                return True
    return False


class Handler(BaseHTTPRequestHandler):
    server_version = "MockTexnavi/1.0"

    def log_message(self, fmt, *args):  # 安静点，别把测试输出刷满
        pass

    def _json(self, code: int, obj: dict) -> None:
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _body(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        if not length:
            return {}
        try:
            return json.loads(self.rfile.read(length).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return {}

    def _bearer(self) -> str:
        auth = self.headers.get("Authorization") or ""
        return auth[7:] if auth.startswith("Bearer ") else ""

    # ------------------------------------------------------------ 路由
    def do_GET(self):  # noqa: N802
        parsed = urlparse(self.path)
        if parsed.path == "/device":
            code = (parse_qs(parsed.query).get("code") or [""])[0]
            ok = _approve(code) if code else False
            return self._json(200 if ok else 404,
                              {"approved": ok, "code": code})
        if parsed.path == "/api/auth/me":
            user = _TOKENS.get(self._bearer())
            if not user:
                return self._json(401, {"message": "登录已失效"})
            return self._json(200, {"user": user})
        return self._json(404, {"message": "no such route"})

    def do_POST(self):  # noqa: N802
        path = urlparse(self.path).path
        data = self._body()

        if path == "/api/auth/device/code":
            device_code = _new_code(18)
            user_code = _new_code(6)
            with _LOCK:
                _DEVICES[device_code] = {"user_code": user_code, "status": "pending",
                                         "created": time.time()}
            return self._json(200, {
                "device_code": device_code,
                "user_code": user_code,
                "verify_url": f"http://{HOST}:{PORT}/device?code={user_code}",
                "interval": 2,
                "expires_in": 120,
            })

        if path == "/api/auth/device/token":
            code = str(data.get("device_code") or "")
            with _LOCK:
                info = _DEVICES.get(code)
                if not info:
                    return self._json(400, {"message": "授权码不存在"})
                if info["status"] == "pending":
                    return self._json(200, {"pending": True})
                if info["status"] == "denied":
                    return self._json(400, {"message": "用户拒绝了授权"})
                token = _new_token()
                _TOKENS[token] = dict(DEMO_USER)
            return self._json(200, {"access_token": token, "user": dict(DEMO_USER)})

        if path == "/api/auth/login":
            email = str(data.get("email") or "")
            pwd = str(data.get("password") or "")
            if email == DEMO_USER["email"] and pwd == "demo1234":
                token = _new_token()
                with _LOCK:
                    _TOKENS[token] = dict(DEMO_USER)
                return self._json(200, {"access_token": token, "user": dict(DEMO_USER)})
            return self._json(401, {"message": "邮箱或密码不正确"})

        if path == "/api/auth/logout":
            with _LOCK:
                _TOKENS.pop(self._bearer(), None)
            return self._json(200, {"ok": True})

        if path == "/mock/approve":
            code = str(data.get("user_code") or "")
            return self._json(200, {"approved": _approve(code)})

        if path == "/mock/state":
            with _LOCK:
                return self._json(200, {"devices": list(_DEVICES.values()),
                                        "tokens": len(_TOKENS)})

        return self._json(404, {"message": "no such route"})


def start(port: int = PORT) -> ThreadingHTTPServer:
    httpd = ThreadingHTTPServer((HOST, port), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else PORT
    srv = start(port)
    print(f"mock 账号服务已启动：http://{HOST}:{port}")
    print(f"  演示账号：{DEMO_USER['email']} / demo1234")
    print(f"  设备授权确认页：http://{HOST}:{port}/device?code=<6位码>")
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        srv.shutdown()
