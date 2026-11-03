import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from smartorch.agent import tools as T
from smartorch.security import platform


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/":
            body = b"<html><body>ok</body></html>"
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Set-Cookie", "session=abc; Secure; HttpOnly")
            self.end_headers()
            self.wfile.write(body)
        elif self.path == "/.well-known/security.txt":
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"Contact: mailto:security@example.com")
        else:
            self.send_response(404)
            self.end_headers()

    def log_message(self, *args):
        pass


@pytest.fixture()
def server():
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()


def test_http_audit_headers_and_cookies(server):
    report = platform.http_audit(server)
    assert report["status"] == 200
    assert "HSTS" in report["missing_security_headers"]
    assert "CSP" in report["missing_security_headers"]
    assert "X-Frame-Options" not in report["missing_security_headers"]
    assert report["cookies"][0]["name"] == "session"
    assert "secure" in report["cookies"][0]["flags"]
    assert report["extras"]["/.well-known/security.txt"]["status"] == 200
    assert report["extras"]["/robots.txt"]["status"] == 404


def test_platform_audit_includes_dns(server):
    report = platform.platform_audit(server)
    assert report["http"]["status"] == 200
    assert "127.0.0.1" in report["dns"]["addresses"]
    assert "tls" not in report
    text = platform.format_report(report)
    assert "Auditoría de plataforma" in text
    assert "HTTP 200" in text


def test_link_local_is_blocked():
    report = platform.platform_audit("http://169.254.169.254/latest/meta-data/")
    assert "link-local" in report["error"]


def test_specs_expose_platform_and_trivy_without_pentest():
    names = [s["function"]["name"] for s in T.specs_for(plan=False, edits=True)]
    assert "platform_audit" in names
    assert "trivy_scan" in names
    assert "nuclei_scan" not in names
    with_pentest = [s["function"]["name"] for s in T.specs_for(plan=False, edits=True, pentest=True)]
    assert "nuclei_scan" in with_pentest


def test_network_tools_require_approval():
    for name in ("platform_audit", "trivy_scan", "nuclei_scan"):
        assert T.is_network(name) is True


def test_binaries_status_includes_nuclei_and_trivy():
    assert "nuclei_scan" in T.pentest_binaries_status()
    assert "trivy_scan" in T.security_binaries_status()
