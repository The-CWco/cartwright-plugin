"""HTTP client for one store's API. The key goes to that store and nowhere else."""

import json
import re
import socket
import urllib.error
import urllib.parse
import urllib.request

KEY = re.compile(r"cw_(live|test)_[A-Za-z0-9_-]{43}")
LOCAL = ("localhost", "127.0.0.1", "::1")
TIMEOUT = 30
MAX_BYTES = 5_000_000


class StoreError(Exception):
    """A refusal or fault, worded for the person using the tools."""


class NotSent(StoreError):
    """The store never handled the request."""


class Unknown(StoreError):
    """The request may or may not have taken effect."""


class Refused(StoreError):
    """The store answered 4xx. ``undecided`` when it never judged the request itself."""

    def __init__(self, status, message, busy=False, code=None):
        super().__init__(f"The store refused this ({status}): {message}")
        self.undecided = busy or status in (401, 403, 404, 429)
        # Newer stores name the cause in ``code``; 1.1 says it only in the text.
        self.moved_nothing = (code in ("refund_failed", "refund_attempt_closed")
                              or "no money moved" in " ".join(message.split()))


class NoRedirect(urllib.request.HTTPRedirectHandler):
    # Following one would hand the key to another address, and turn a POST into a GET.
    def redirect_request(self, *args):
        return None


def base_url(value):
    parts = urllib.parse.urlsplit(value.strip())
    try:
        port = parts.port
    except ValueError:
        port = -1
    local = parts.hostname in LOCAL
    if parts.scheme != "https" and not (parts.scheme == "http" and local):
        raise StoreError("The store address must start with https:// (http:// works only for localhost).")
    if not parts.hostname or port == -1 or parts.username or parts.password or parts.query or parts.fragment:
        raise StoreError("The store address must look like https://api.example.com")
    path = re.sub(r"(/api(/v1)?)?/*$", "", parts.path)
    return f"{parts.scheme}://{parts.netloc}{path}/api/v1/", local


def _refusal(status, raw):
    try:
        body = json.loads(raw)
    except ValueError:  # a proxy's HTML page helps nobody
        return Refused(status, "no reason given")
    if not isinstance(body, dict) or not isinstance(body.get("error"), str):
        return Refused(status, json.dumps(body))
    details = body.get("details") or {}
    message = body["error"] + (f" {json.dumps(details)}" if details else "")
    # A lock timeout: another request may still be at work on the same row.
    return Refused(status, message, busy=isinstance(details, dict) and "sqlstate" in details, code=body.get("code"))


class Store:
    def __init__(self, url, key):
        # An option left unset can arrive as its own placeholder.
        url, key = ("" if value.startswith("${") else value.strip() for value in (url or "", key or ""))
        if not url or not key:
            raise StoreError(
                "No store is connected. The user runs `/plugin configure cartwright@cartwright` and enters the "
                "store address and an API key from the store's admin, under API keys. Never ask for the key in chat."
            )
        self.base, local = base_url(url)
        match = KEY.fullmatch(key)
        if not match:
            raise StoreError(
                "The API key is not one these tools can use. They need a key that starts with cw_live_ or cw_test_, "
                "made in Cartwright 1.1 or later. The user enters it with `/plugin configure cartwright@cartwright`."
            )
        self.key, self.mode = key, match.group(1)
        handlers = [NoRedirect]
        if local:
            handlers.append(urllib.request.ProxyHandler({}))
        self.opener = urllib.request.build_opener(*handlers)

    def get(self, path, **query):
        query = {name: value for name, value in query.items() if value is not None}
        return self._call("GET", path, query=query)

    def dry_run(self, path, body):
        answer = self._call("POST", path, body=body, query={"dry_run": "true"})
        if answer.get("dry_run") is not True or not isinstance(answer.get("preview"), list):
            raise StoreError("The store did not answer with a preview. These tools need Cartwright 1.1 or later.")
        return answer["preview"]

    def write(self, method, path, body, idempotency_key):
        return self._call(method, path, body=body, idempotency_key=idempotency_key)

    def _call(self, method, path, body=None, query=None, idempotency_key=None):
        url = self.base + path + ("?" + urllib.parse.urlencode(query) if query else "")
        headers = {"Authorization": f"ApiKey {self.key}", "Accept": "application/json",
                   "User-Agent": "cartwright-plugin"}
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        if idempotency_key:
            headers["Idempotency-Key"] = idempotency_key
        request = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with self.opener.open(request, timeout=TIMEOUT) as response:
                raw = response.read(MAX_BYTES + 1)
        except urllib.error.HTTPError as error:
            with error:
                self._raise_for(error)
        except urllib.error.URLError as error:
            if isinstance(error.reason, (ConnectionRefusedError, socket.gaierror)):
                raise NotSent("The store could not be reached. Check the address and that it is running.") from None
            raise Unknown("The connection to the store failed before it answered.") from None
        except Exception as error:  # noqa: BLE001  a timeout or a broken answer, at any point of the read
            raise Unknown(f"The store's answer did not arrive ({type(error).__name__}).") from None
        try:
            answer = json.loads(raw)
        except ValueError:
            answer = None
        if len(raw) > MAX_BYTES or not isinstance(answer, dict):
            raise Unknown("The store sent an answer these tools cannot read.")
        return answer

    @staticmethod
    def _raise_for(error):
        if 300 <= error.code < 400:
            raise NotSent("The store address redirects elsewhere. Set the address the API itself answers on.")
        if error.code >= 500 or error.code == 408:
            raise Unknown(f"The store had an internal error ({error.code}).")
        try:
            raw = error.read(MAX_BYTES)
        except Exception:  # noqa: BLE001  the status alone decides
            raw = b""
        raise _refusal(error.code, raw)
