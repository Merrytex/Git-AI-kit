"""Verify rendered configs, optionally exercising a disposable Nginx and TLS."""

from contextlib import closing
from http.server import BaseHTTPRequestHandler, HTTPServer
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "render_gateway.py"


def render(mode, *args, **kwargs):
    port = kwargs.get("port", 18081)
    return subprocess.check_output(
        [sys.executable, "-B", str(SCRIPT), mode, "--project", "asset", "--port", str(port), *args],
        universal_newlines=True, stderr=subprocess.PIPE,
    )


class GatewayTest(unittest.TestCase):
    def test_challenge_and_https(self):
        challenge = render("challenge", "--host", "assets.example.org")
        for absent in ("proxy_pass", "listen 443", "ssl_certificate", "return 308"):
            self.assertNotIn(absent, challenge)
        self.assertIn("location ^~ /.well-known/acme-challenge/", challenge)
        self.assertIn("try_files $uri =404;", challenge)
        tls = render("https", "--host", "203.0.113.8")
        self.assertIn("location ^~ /.well-known/acme-challenge/", tls)
        self.assertIn("return 308 https://203.0.113.8$request_uri;", tls)
        self.assertIn("ssl_certificate /etc/letsencrypt/live/203.0.113.8/fullchain.pem;", tls)
        self.assertIn("ssl_certificate_key /etc/letsencrypt/live/203.0.113.8/privkey.pem;", tls)
        self.assertIn('"$request_method $uri $server_protocol"', tls)

    def test_proxy_path_semantics(self):
        for route, prefix, uri in (
            ("template", "/asset/api/v1/", "/api/v1/"),
            ("preserve-prefix", "/asset/", ""),
            ("strip-prefix", "/asset/", "/"),
        ):
            with self.subTest(route=route):
                snippet = render("location", "--route", route)
                self.assertIn("location ^~ {} {{".format(prefix), snippet)
                self.assertIn("proxy_pass http://127.0.0.1:18081{};".format(uri), snippet)
                self.assertIn("access_log off;", snippet)
                self.assertNotIn("server {", snippet)

    def test_invalid_args(self):
        for mode, args in (
            ("https", ()),
            ("https", ("--host", "example.org;")),
            ("https", ("--host", "https://example.org")),
            ("https", ("--host", "example.org:443")),
            ("https", ("--host", "999.1.1.1")),
            ("location", ("--project", "../other")),
            ("location", ("--port", "443")),
            ("challenge", ("--host", "example.org", "--webroot", "/var/www/../nginx")),
            ("challenge", ("--host", "example.org", "--webroot", "//")),
            ("https", ("--host", "example.org", "--certificate", "/etc/pki/example.pem")),
        ):
            with self.subTest(mode=mode, args=args), self.assertRaises(subprocess.CalledProcessError):
                render(mode, *args)

    @unittest.skipUnless(os.getenv("RUN_NGINX_TEST") == "1"
                         and all(shutil.which(x) for x in ("nginx", "openssl", "curl")),
                         "设置 RUN_NGINX_TEST=1，并安装 Nginx、OpenSSL 和 curl")
    def test_live_gateway(self):
        class Upstream(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.end_headers()
                self.wfile.write("{} {}".format(self.path, self.headers["X-Forwarded-Proto"]).encode())

            def log_message(self, *_):
                pass

        with tempfile.TemporaryDirectory() as work, HTTPServer(("127.0.0.1", 0), Upstream) as app:
            worker = threading.Thread(target=app.serve_forever, daemon=True)
            worker.start()
            try:
                root = Path(work)
                root.chmod(0o755)
                host = "assets.example.org"
                cert, key = root / "cert.pem", root / "key.pem"
                subprocess.run(
                    ["openssl", "req", "-x509", "-nodes", "-newkey", "rsa:2048", "-days", "1",
                     "-subj", "/CN=" + host, "-addext", "subjectAltName=DNS:" + host,
                     "-keyout", str(key), "-out", str(cert)],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True,
                )
                challenge = root / ".well-known" / "acme-challenge" / "probe"
                challenge.parent.mkdir(parents=True)
                challenge.write_text("acme-proof")
                with closing(socket.socket()) as plain_sock, closing(socket.socket()) as tls_sock:
                    plain_sock.bind(("127.0.0.1", 0))
                    tls_sock.bind(("127.0.0.1", 0))
                    plain_port = plain_sock.getsockname()[1]
                    tls_port = tls_sock.getsockname()[1]
                config = render("https", "--host", host, "--webroot", work, "--route", "preserve-prefix",
                                "--certificate", str(cert), "--private-key", str(key),
                                port=app.server_port)
                config = config.replace("listen 80;", "listen 127.0.0.1:{};".format(plain_port))
                config = config.replace("listen 443 ssl;", "listen 127.0.0.1:{} ssl;".format(tls_port))
                config = config.replace("/var/log/nginx/asset.access.log", str(root / "access.log"))
                nginx = root / "nginx.conf"
                nginx.write_text("pid {}/nginx.pid;\nerror_log stderr;\nevents {{}}\nhttp {{\n{}\n}}\n"
                                 .format(work, config))
                command = ["nginx", "-e", "stderr", "-p", work, "-c", str(nginx)]
                subprocess.run(command + ["-t"], check=True, stderr=subprocess.PIPE)

                def curl(port, path, *extra):
                    scheme = "https" if port == tls_port else "http"
                    return subprocess.check_output(
                        ["curl", "-fsS", "--noproxy", "*", "--max-time", "2",
                         "--resolve", "{}:{}:127.0.0.1".format(host, port), *extra,
                         "{}://{}:{}{}".format(scheme, host, port, path)],
                        universal_newlines=True, stderr=subprocess.PIPE,
                    )

                with subprocess.Popen(command + ["-g", "daemon off;"], stderr=subprocess.DEVNULL) as proc:
                    try:
                        for _ in range(30):
                            try:
                                text = curl(plain_port, "/.well-known/acme-challenge/probe")
                                break
                            except subprocess.CalledProcessError:
                                if proc.poll() is not None:
                                    self.fail("临时 Nginx 启动失败")
                                time.sleep(0.1)
                        else:
                            self.fail("等待临时 Nginx 超时")
                        self.assertEqual(text, "acme-proof")
                        headers = curl(plain_port, "/asset/webapp/?x=1", "-D", "-", "-o", "/dev/null")
                        self.assertIn("308 Permanent Redirect", headers)
                        self.assertIn("https://assets.example.org/asset/webapp/?x=1", headers)
                        response = curl(tls_port, "/asset/api/v1/health?example=1", "--cacert", str(cert))
                        self.assertEqual(response, "/asset/api/v1/health?example=1 https")
                    finally:
                        proc.terminate()
                self.assertNotIn("example=1", (root / "access.log").read_text())
            finally:
                app.shutdown()
                worker.join()


if __name__ == "__main__":
    unittest.main(verbosity=2)
