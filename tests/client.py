"""A TestClient that posts like the app's own pages: with the session's CSRF token in the X-CSRF-Token header."""

import base64
import json
import re
from typing import Any

from fastapi.testclient import TestClient as _TestClient
from itsdangerous import BadSignature, TimestampSigner

from app import config, csrf


class TestClient(_TestClient):
    __test__ = False  # not a test class, despite the name

    def session_data(self) -> dict[str, Any]:
        cookie = self.cookies.get("pod_session")
        if not cookie:
            return {}
        try:
            raw = TimestampSigner(config.secret_key()).unsign(cookie.encode())
        except BadSignature:
            return {}
        data = json.loads(base64.b64decode(raw))
        return data if isinstance(data, dict) else {}

    def csrf_token(self) -> str:
        token = self.session_data().get(csrf.SESSION_KEY)
        if not token:
            page = super().request("GET", "/login")
            m = re.search(r'<meta name="csrf-token" content="([^"]+)"', page.text)
            assert m, "no CSRF token on the login page"
            token = m.group(1)
        return str(token)

    def request(self, method: str, url: Any, *args: Any, **kwargs: Any) -> Any:  # type: ignore[override]
        if method.upper() not in csrf.SAFE_METHODS:
            headers = dict(kwargs.get("headers") or {})
            if not any(k.lower() == csrf.HEADER.lower() for k in headers):
                headers[csrf.HEADER] = self.csrf_token()
            kwargs["headers"] = headers
        return super().request(method, url, *args, **kwargs)
