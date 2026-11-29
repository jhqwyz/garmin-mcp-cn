"""Read-only Garmin Personal API transport; keys and bearer tokens stay local.

Protocol reference: https://github.com/garmin/connect-personal-api-python
Regional routing: https://github.com/Likenttt/connect-personal-api-ts
"""
import base64
from collections import OrderedDict
import json
import math
import re
import threading
import time

import requests


TOKEN_PATH = "/personalapitoken-service/personal-api/personal-api-key/token"
PROFILE_PATH = "/userprofile-service/userprofile/settings"


class PersonalApiError(Exception):
    """Safe to return to MCP: never includes remote bodies or credentials."""


class PersonalApiClient:
    def __init__(self, api_key: str, *, china: bool = False):
        if not api_key or len(api_key) > 32768 or any(not 33 <= ord(c) <= 126 for c in api_key):
            raise ValueError("Personal API Key must be a non-empty printable ASCII value without whitespace")
        self.base_url = "https://personal.connectapi.garmin." + ("cn" if china else "com")
        self._api_key = api_key
        self._token = None
        self._expires_at = 0
        self._session = requests.Session()
        # Serialize refresh and session use when MCP executes tools in worker threads.
        self._lock = threading.Lock()
        self._cache = OrderedDict()
        self._retry_at = 0

    def close(self):
        self._session.close()

    def _request(self, method, path, authorization, params=None):
        try:
            with self._session.request(
                method, self.base_url + path, params=params,
                headers={"Authorization": authorization, "Accept": "*/*" if method == "POST" else "application/json"},
                timeout=(5, 15), allow_redirects=False, stream=True,
            ) as response:
                status = response.status_code
                if status == 401 and method == "GET":
                    return status, b""
                if status == 429:
                    retry = response.headers.get("Retry-After", "60")
                    seconds = int(retry) if retry.isdigit() else 60
                    seconds = max(1, min(seconds, 86400))
                    self._retry_at = time.monotonic() + seconds
                    raise PersonalApiError(f"Garmin rate limit (429). Retry after {seconds} seconds.")
                if status in {401, 403}:
                    raise PersonalApiError(f"Garmin denied Personal API access ({status}). Check the Key, expiration, permissions and region.")
                if not 200 <= status < 300:
                    raise PersonalApiError(f"Garmin Personal API returned HTTP {status}. No automatic retry was made.")
                limit = 32768 if method == "POST" else 16 * 1024 * 1024
                body = bytearray()
                deadline = time.monotonic() + 15
                for chunk in response.iter_content(65536):
                    body.extend(chunk)
                    if len(body) > limit or time.monotonic() > deadline:
                        raise PersonalApiError("Garmin response exceeded the size or read time limit.")
                return status, bytes(body)
        except requests.RequestException:
            raise PersonalApiError("Garmin Personal API connection failed or timed out. Try again later.") from None

    def _access_token(self):
        if self._token and self._expires_at > time.time() + 60:
            return self._token
        _, body = self._request("POST", TOKEN_PATH, f"ApiKey {self._api_key}")
        try:
            token = body.decode("ascii").strip()
            parts = token.split(".")
            if len(parts) != 3 or any(not re.fullmatch(r"[A-Za-z0-9_-]+", p) for p in parts):
                raise ValueError
            payload = json.loads(base64.urlsafe_b64decode(parts[1] + "=" * (-len(parts[1]) % 4)))
            expires = payload["exp"]
            # Decode only to schedule refresh; Garmin verifies the JWT signature.
            if isinstance(expires, bool) or not isinstance(expires, (int, float)) or not math.isfinite(expires) or expires <= time.time():
                raise ValueError
        except (ValueError, KeyError, TypeError, UnicodeError):
            raise PersonalApiError("Garmin returned an invalid or expired access token.") from None
        self._token, self._expires_at = token, expires
        return token

    def get(self, path: str, params: dict | None = None):
        if not re.fullmatch(r"/[A-Za-z0-9_/-]+", path) or "//" in path or path.startswith("/personalapitoken-service"):
            raise ValueError("Use a relative Garmin data endpoint")
        with self._lock:
            if time.monotonic() < self._retry_at:
                raise PersonalApiError("Garmin rate limit (429). Wait before requesting more data.")
            cache_key = (path, tuple(sorted((params or {}).items())))
            cached = self._cache.get(cache_key)
            if cached and cached[0] > time.monotonic():
                return json.loads(cached[1])
            token = self._access_token()
            status, body = self._request("GET", path, f"Bearer {token}", params)
            if status == 401:
                self._token = None
                self._cache.clear()
                token = self._access_token()
                status, body = self._request("GET", path, f"Bearer {token}", params)
            if status == 401:
                self._token = None
                raise PersonalApiError("Garmin rejected the renewed token (401). Check or replace the Personal API Key.")
            try:
                data = json.loads(body) if body.strip() else None
            except (ValueError, UnicodeError):
                raise PersonalApiError("Garmin Personal API returned invalid JSON.") from None
            # Bound both entry count and entry size; do not retain large time series.
            if len(body) <= 256 * 1024:
                self._cache[cache_key] = (time.monotonic() + 60, json.dumps(data))
                self._cache.move_to_end(cache_key)
                while len(self._cache) > 32:
                    self._cache.popitem(last=False)
            return data
