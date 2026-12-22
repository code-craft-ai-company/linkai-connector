#!/usr/bin/env python3
"""Check that a Link-AI service is ready for Claude to connect to.

    python3 scripts/check_connector.py https://linkai.example.com
    python3 scripts/check_connector.py https://linkai.example.com --register
    python3 scripts/check_connector.py https://linkai.example.com --public

Python 3.9+, standard library only. Signs in nowhere and sends no credential.
Exit codes: 0 every check passed, 1 a check failed, 2 usage.
"""

import argparse
import json
import sys
import urllib.error
import urllib.request
from urllib.parse import urlencode, urlsplit

TIMEOUT_S = 15
MAX_BODY = 262_144
HOSTED_CALLBACK = "https://claude.ai/api/mcp/auth_callback"
LOOPBACK_CALLBACK = "http://localhost:53682/callback"
CLAUDE_CODE_CLIENT = "https://claude.ai/oauth/claude-code-client-metadata"
# RFC 7636's example challenge: well formed, and never redeemed.
CHALLENGE = "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM"
#: Pages that must not answer from the internet when only the connector is published.
PRIVATE_PATHS = ("/", "/sign-in", "/api/v1/setup", "/api/v1/system/health")


class Unreachable(Exception):
    pass


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


_opener = urllib.request.build_opener(_NoRedirect)


def fetch(method, url, *, body=None):
    """Return (status, headers, text). Redirects are answers, not followed."""
    data = None if body is None else json.dumps(body).encode()
    headers = {"Accept": "application/json, text/event-stream", "User-Agent": "linkai-connector-check"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with _opener.open(request, timeout=TIMEOUT_S) as answer:
            return answer.status, answer.headers, answer.read(MAX_BODY).decode("utf-8", "replace")
    except urllib.error.HTTPError as error:
        with error:
            return error.code, error.headers, error.read(MAX_BODY).decode("utf-8", "replace")
    except (OSError, ValueError) as error:
        raise Unreachable(str(getattr(error, "reason", error))) from None


def as_object(text):
    try:
        found = json.loads(text)
    except ValueError:
        return {}
    return found if isinstance(found, dict) else {}


class Checker:
    def __init__(self, base, *, out=print):
        self.base = base
        self.failures = 0
        self._out = out

    def ok(self, text):
        self._out("ok    " + text)

    def note(self, text):
        self._out("note  " + text)

    def fail(self, text, fix):
        self.failures += 1
        self._out("FAIL  " + text)
        self._out("      " + fix)

    def expect(self, name, found, wanted, fix):
        if found == wanted:
            self.ok("{}: {}".format(name, found))
        else:
            self.fail("{} is {!r}, expected {!r}".format(name, found, wanted), fix)

    # -- Checks --------------------------------------------------------------

    def discovery(self):
        """Return the authorization server's metadata, or None to stop."""
        url_fix = "Set LINKAI_PUBLIC_URL to exactly the address you give Claude, then restart Link-AI."
        status, _, text = fetch("GET", self.base + "/.well-known/oauth-protected-resource/mcp")
        if status != 200:
            self.fail("connector discovery answered {}".format(status),
                      "Set LINKAI_CONNECTORS=on and restart Link-AI. If it is on, the proxy blocks this path.")
            return None
        resource = as_object(text)
        self.expect("resource", resource.get("resource"), self.base + "/mcp", url_fix)
        self.expect("authorization server", resource.get("authorization_servers"), [self.base], url_fix)

        status, _, text = fetch("GET", self.base + "/.well-known/oauth-authorization-server")
        server = as_object(text)
        if status != 200 or not server:
            self.fail("OAuth metadata answered {}".format(status), "Let the proxy pass /.well-known/ paths through.")
            return None
        self.expect("issuer", server.get("issuer"), self.base, url_fix)
        if "S256" in (server.get("code_challenge_methods_supported") or []):
            self.ok("PKCE with S256")
        else:
            self.fail("S256 is not offered", "Claude needs PKCE with S256; update Link-AI.")
        return server

    def challenge(self):
        status, headers, _ = fetch("POST", self.base + "/mcp",
                                   body={"jsonrpc": "2.0", "id": 1, "method": "ping"})
        wanted = 'resource_metadata="{}/.well-known/oauth-protected-resource/mcp"'.format(self.base)
        if status == 401 and wanted in (headers.get("WWW-Authenticate") or ""):
            self.ok("/mcp asks for sign-in (401)")
        else:
            self.fail("/mcp without a token answered {}, or its WWW-Authenticate header is missing or wrong".format(
                status), "Let the proxy pass POST /mcp and the WWW-Authenticate header through unchanged.")

    def authorize(self, name, client_id, redirect_uri, fix):
        """Open the sign-in page as Claude would. Without a browser session it redirects to /sign-in."""
        query = urlencode({"response_type": "code", "client_id": client_id, "redirect_uri": redirect_uri,
                           "code_challenge": CHALLENGE, "code_challenge_method": "S256", "state": "check",
                           "scope": "linkai.agent", "resource": self.base + "/mcp"})
        status, headers, text = fetch("GET", self.base + "/oauth/authorize?" + query)
        path = urlsplit(headers.get("Location") or "").path
        if status in (302, 303) and path == "/sign-in":
            self.ok("{} can start sign-in".format(name))
        elif status == 404:
            self.note("{}: sign-in is not published here; run this on the tailnet to check it".format(name))
        else:
            code = next((item for item in ("connector.client_invalid", "connector.client_metadata_unreachable",
                                           "connector.redirect_not_allowed", "connector.resource_invalid")
                         if item in text), "status {}".format(status))
            self.fail("{} cannot start sign-in ({})".format(name, code), fix)

    def metadata_client(self, server):
        if not server.get("client_id_metadata_document_supported"):
            self.ok("clients register themselves (metadata documents are off)")
            return
        self.authorize("Claude Code", CLAUDE_CODE_CLIENT, LOOPBACK_CALLBACK,
                       "Set LINKAI_CONNECTOR_METADATA_HOSTS=none and restart Link-AI (see README, step 1).")

    def register(self):
        for name, callback in (("claude.ai", HOSTED_CALLBACK), ("Claude Code", LOOPBACK_CALLBACK)):
            status, _, text = fetch("POST", self.base + "/oauth/register", body={
                "client_name": "Connector check", "redirect_uris": [callback],
                "grant_types": ["authorization_code", "refresh_token"], "response_types": ["code"],
                "token_endpoint_auth_method": "none"})
            answer = as_object(text)
            if status != 201 or not answer.get("client_id"):
                self.fail("{} cannot register ({} {})".format(name, status, answer.get("error", "")).rstrip(),
                          "429: try again in an hour. Otherwise check LINKAI_CONNECTOR_REDIRECT_URIS includes "
                          + HOSTED_CALLBACK + ".")
                continue
            self.ok("{} can register".format(name))
            self.authorize(name + " (registered)", answer["client_id"], callback,
                           "Check LINKAI_PUBLIC_URL and LINKAI_CONNECTOR_REDIRECT_URIS.")

    def public(self):
        self.note("--public means something only from a machine that is off the tailnet")
        for path in PRIVATE_PATHS:
            status, _, _ = fetch("GET", self.base + path)
            if status in (403, 404):
                self.ok("{} is not public ({})".format(path, status))
            else:
                self.fail("{} answers {} from here".format(path, status),
                          "Publish only the connector's paths (deploy/Caddyfile).")


def main(argv=None):
    parser = argparse.ArgumentParser(description="Check that a Link-AI service is ready for Claude to connect to.")
    parser.add_argument("url", help="the service's address, e.g. https://linkai.example.com")
    parser.add_argument("--register", action="store_true",
                        help="also register two test clients, which Link-AI deletes after 24 idle hours; "
                             "counts towards its limit of 10 registrations an hour")
    parser.add_argument("--public", action="store_true",
                        help="also check that the rest of Link-AI is closed; run it off the tailnet")
    options = parser.parse_args(argv)
    base = options.url.rstrip("/")
    parts = urlsplit(base)
    if parts.scheme not in ("https", "http") or not parts.hostname or parts.path or parts.query or parts.fragment:
        parser.error("give the service's address alone, such as https://linkai.example.com")

    checker = Checker(base)
    if parts.scheme == "http":
        checker.note("this is http; claude.ai needs https")
    try:
        server = checker.discovery()
        if server is not None:
            checker.challenge()
            checker.metadata_client(server)
            if options.register:
                checker.register()
        if options.public:
            checker.public()
    except Unreachable as error:
        checker.fail("cannot reach {} ({})".format(base, error),
                     "Check the address, and that this machine is on the tailnet or the service is public.")
    print("\n{}".format("Ready." if not checker.failures else "{} problem(s).".format(checker.failures)))
    return 1 if checker.failures else 0


if __name__ == "__main__":
    sys.exit(main())
