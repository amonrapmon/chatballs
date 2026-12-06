"""Synthetic HTTP regression for the canonical frontend access-log policy."""
import os
import shutil
import socket
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

import pytest

NGINX = os.getenv("NGINX_BINARY") or shutil.which("nginx")
CONFIG = Path(__file__).resolve().parents[2] / "deploy/nginx/frontend.production.conf"


@pytest.mark.skipif(not NGINX, reason="Nginx binary not available")
@pytest.mark.parametrize("path", [
    "/api/v1/operator-oauth/00000000-0000-0000-0000-000000000001/token/",
    "/api/v1/operator-provision/redeem/",
])
def test_oauth_access_and_upstream_errors_omit_credentials(tmp_path, path):
    class Upstream(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            self.rfile.read(int(self.headers["Content-Length"]))
            self.send_response(400)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *_):
            pass

    upstream = ThreadingHTTPServer(("127.0.0.1", 0), Upstream)
    thread = threading.Thread(target=upstream.serve_forever)
    thread.start()
    stopped = False
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    src = CONFIG.read_text().replace("listen 80;", f"listen 127.0.0.1:{port};").replace(
        "set $backend_app backend-app:8000;", f"set $backend_app 127.0.0.1:{upstream.server_port};"
    ).replace("/var/log/nginx/access.log", str(tmp_path / "access.log"))
    config = tmp_path / "nginx.conf"
    config.write_text(
        f"pid {tmp_path}/nginx.pid; error_log {tmp_path}/error.log warn; "
        "events {} http { client_body_temp_path body; proxy_temp_path proxy; "
        f"fastcgi_temp_path fcgi; uwsgi_temp_path uwsgi; scgi_temp_path scgi; {src} }}"
    )
    marker = "OAUTH_SYNTHETIC_"
    req = Request(
        f"http://127.0.0.1:{port}{path}?state={marker}STATE&code={marker}CODE",
        headers={"Authorization": f"Basic {marker}SECRET", "Referer": f"https://example.test/?state={marker}REFERER"},
        data=f"code_verifier={marker}VERIFIER&access_token={marker}ACCESS&refresh_token={marker}REFRESH".encode(),
    )

    def status():
        try:
            with urlopen(req, timeout=1) as response:
                return response.status
        except HTTPError as error:
            return error.code

    try:
        nginx = subprocess.Popen(
            [NGINX, "-p", str(tmp_path) + "/", "-c", str(config), "-g", "daemon off;"],
            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
        )
        try:
            for _ in range(50):
                if nginx.poll() is not None:
                    pytest.fail(nginx.stderr.read().decode())
                try:
                    result = status()
                    break
                except URLError:
                    time.sleep(0.05)
            else:
                pytest.fail("Nginx did not start")
            assert result == 400
            upstream.shutdown()
            upstream.server_close()
            stopped = True
            assert status() == 502
        finally:
            nginx.terminate()
            nginx.wait(timeout=5)
        access = (tmp_path / "access.log").read_text()
        assert f'"POST {path}" 400' in access
        assert f'"POST {path}" 502' in access
        assert "request_id=" in access
        assert marker not in access + (tmp_path / "error.log").read_text()
    finally:
        if not stopped:
            upstream.shutdown()
            upstream.server_close()
        thread.join(timeout=5)
