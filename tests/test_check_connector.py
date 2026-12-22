"""Tests for scripts/check_connector.py, against a small fake Link-AI on loopback."""

import contextlib
import io
import json
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import check_connector  # noqa: E402


class FakeLinkAI:
    """A ready service. Tests change its attributes to break it."""

    def __init__(self):
        self.enabled = True
        self.public_url = None
        self.metadata_documents = False
        self.refuses_claude_code = False
        self.private_status = 404
        self.registered = []
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                fake.answer(self, "GET", None)

            def do_POST(self):
                fake.answer(self, "POST", self.rfile.read(int(self.headers.get("Content-Length") or 0)))

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = "http://127.0.0.1:{}".format(self.server.server_port)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()

    def answer(self, request, method, body):
        base = self.public_url or self.url
        parts = urlsplit(request.path)
        status, headers, document = self.private_status, {}, {}
        if not self.enabled:
            status = 404
        elif parts.path == "/.well-known/oauth-protected-resource/mcp":
            status, document = 200, {"resource": base + "/mcp", "authorization_servers": [base]}
        elif parts.path == "/.well-known/oauth-authorization-server":
            status, document = 200, {"issuer": base, "code_challenge_methods_supported": ["S256"]}
            if self.metadata_documents:
                document["client_id_metadata_document_supported"] = True
        elif parts.path == "/mcp" and method == "POST":
            status = 401
            headers["WWW-Authenticate"] = (
                'Bearer resource_metadata="{}/.well-known/oauth-protected-resource/mcp"'.format(base))
        elif parts.path == "/oauth/register" and method == "POST":
            self.registered.append(json.loads(body)["redirect_uris"][0])
            status, document = 201, {"client_id": "oc_TEST"}
        elif parts.path == "/oauth/authorize":
            client = parse_qs(parts.query)["client_id"][0]
            if self.refuses_claude_code and client.startswith("https://"):
                status, document = 400, {"code": "connector.client_invalid"}
            else:
                status, headers["Location"] = 303, "/sign-in?return_to=x"
        payload = json.dumps(document).encode()
        request.send_response(status)
        for name, value in headers.items():
            request.send_header(name, value)
        request.send_header("Content-Length", str(len(payload)))
        request.end_headers()
        request.wfile.write(payload)


class CheckConnectorTests(unittest.TestCase):
    def setUp(self):
        self.fake = FakeLinkAI()
        self.addCleanup(self.fake.close)

    def run_check(self, *options, url=None):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = check_connector.main([url or self.fake.url, *options])
        return code, out.getvalue()

    def test_ready_service_passes(self):
        code, out = self.run_check()
        self.assertEqual(code, 0, out)
        self.assertIn("Ready.", out)
        self.assertEqual(self.fake.registered, [])

    def test_trailing_slash_is_accepted(self):
        self.assertEqual(self.run_check(url=self.fake.url + "/")[0], 0)

    def test_connectors_off(self):
        self.fake.enabled = False
        code, out = self.run_check()
        self.assertEqual(code, 1)
        self.assertIn("LINKAI_CONNECTORS=on", out)

    def test_other_public_url(self):
        self.fake.public_url = "https://other.example.com"
        code, out = self.run_check()
        self.assertEqual(code, 1)
        self.assertIn("LINKAI_PUBLIC_URL", out)

    def test_refused_claude_code_metadata(self):
        self.fake.metadata_documents = self.fake.refuses_claude_code = True
        code, out = self.run_check()
        self.assertEqual(code, 1)
        self.assertIn("LINKAI_CONNECTOR_METADATA_HOSTS=none", out)

    def test_accepted_claude_code_metadata(self):
        self.fake.metadata_documents = True
        self.assertEqual(self.run_check()[0], 0)

    def test_register_tries_both_callbacks(self):
        code, out = self.run_check("--register")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.fake.registered,
                         [check_connector.HOSTED_CALLBACK, check_connector.LOOPBACK_CALLBACK])

    def test_public_passes_when_the_rest_is_closed(self):
        self.assertEqual(self.run_check("--public")[0], 0)

    def test_public_fails_when_the_rest_is_open(self):
        self.fake.private_status = 200
        code, out = self.run_check("--public")
        self.assertEqual(code, 1)
        self.assertIn("deploy/Caddyfile", out)

    def test_unreachable(self):
        self.fake.close()
        code, out = self.run_check()
        self.assertEqual(code, 1)
        self.assertIn("cannot reach", out)

    def test_url_with_a_path_is_a_usage_error(self):
        with self.assertRaises(SystemExit) as raised, contextlib.redirect_stderr(io.StringIO()):
            self.run_check(url=self.fake.url + "/mcp")
        self.assertEqual(raised.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
