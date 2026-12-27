import json
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

from fastapi.testclient import TestClient

import main
import user_store
import hashlib


def _configure_browser(monkeypatch, upstream):
    monkeypatch.setenv("SHIBL_ADMIN_KEY", "test-owner-key")
    device = "remote-owner-device-00000000000000000000001"
    user_store.set_owner_config("owner_device_hash", hashlib.sha256(device.encode()).hexdigest())
    monkeypatch.setenv("SHIBL_BRIDGE_KEY", "test-bridge-secret")
    monkeypatch.setenv("SHIBL_BROWSER_INTERNAL_URL", upstream)
    monkeypatch.setenv("SHIBL_BROWSER_USER", "owner")
    monkeypatch.setenv("SHIBL_BROWSER_PASSWORD", "browser-password")
    monkeypatch.delenv("RENDER_EXTERNAL_HOSTNAME", raising=False)


def test_browser_cookie_is_signed_and_expires(monkeypatch):
    monkeypatch.setenv("SHIBL_BRIDGE_KEY", "cookie-secret")
    token = main._browser_cookie_value(int(time.time()) + 60)
    assert main._browser_cookie_valid(token)
    assert not main._browser_cookie_valid(token + "tampered")
    expired = main._browser_cookie_value(int(time.time()) - 1)
    assert not main._browser_cookie_valid(expired)


def test_browser_session_requires_owner_key(monkeypatch):
    _configure_browser(monkeypatch, "http://127.0.0.1:1")
    with TestClient(main.app) as client:
        denied = client.post("/api/browser/session")
        assert denied.status_code == 403
        wrong_device = client.post("/api/browser/session", headers={"x-admin-key":"test-owner-key", "x-owner-device":"some-other-device-000000000000000000000000"})
        assert wrong_device.status_code == 403
        allowed = client.post("/api/browser/session", headers={"x-admin-key":"test-owner-key", "x-owner-device":"remote-owner-device-00000000000000000000001"})
        assert allowed.status_code == 200
        assert allowed.json()["scope"] == "owner_only"
        assert "shibl_browser_session" in allowed.cookies


def test_browser_proxy_forwards_to_private_upstream(monkeypatch):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            payload = json.dumps({
                "path": self.path,
                "auth": self.headers.get("Authorization"),
            }).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *_args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        _configure_browser(monkeypatch, f"http://127.0.0.1:{server.server_port}")
        with TestClient(main.app) as client:
            blocked = client.get("/browser/")
            assert blocked.status_code == 401
            session = client.post("/api/browser/session", headers={"x-admin-key":"test-owner-key", "x-owner-device":"remote-owner-device-00000000000000000000001"})
            assert session.status_code == 200
            proxied = client.get("/browser/")
            assert proxied.status_code == 200
            payload = proxied.json()
            assert payload["path"] == "/browser/"
            assert payload["auth"] == "Basic " + "b3duZXI6YnJvd3Nlci1wYXNzd29yZA=="
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_browser_websocket_proxy_relays_interactive_stream(monkeypatch):
    import asyncio
    import socket
    from websockets.asyncio.server import serve

    probe = socket.socket()
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()

    loop = asyncio.new_event_loop()
    ready = threading.Event()
    controls = {}

    async def echo_handler(connection):
        async for message in connection:
            await connection.send("echo:" + message)

    async def run_server():
        stop = asyncio.Event()
        controls["stop"] = stop
        async with serve(echo_handler, "127.0.0.1", port):
            ready.set()
            await stop.wait()

    def runner():
        asyncio.set_event_loop(loop)
        loop.run_until_complete(run_server())

    thread = threading.Thread(target=runner, daemon=True)
    thread.start()
    assert ready.wait(5)
    try:
        _configure_browser(monkeypatch, f"http://127.0.0.1:{port}")
        with TestClient(main.app) as client:
            session = client.post("/api/browser/session", headers={"x-admin-key":"test-owner-key", "x-owner-device":"remote-owner-device-00000000000000000000001"})
            assert session.status_code == 200
            with client.websocket_connect("/browser/ws") as websocket:
                websocket.send_text("mouse-keyboard-stream")
                assert websocket.receive_text() == "echo:mouse-keyboard-stream"
    finally:
        loop.call_soon_threadsafe(controls["stop"].set)
        thread.join(timeout=5)
        loop.close()
