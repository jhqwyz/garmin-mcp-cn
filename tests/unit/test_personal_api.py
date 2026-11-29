"""Offline tests for region isolation, refresh, limits and safe failures."""
import base64
from concurrent.futures import ThreadPoolExecutor
import json
import time
from unittest.mock import Mock

import pytest
import requests

from garmin_mcp import config, personal_api
from garmin_mcp.personal_api import PersonalApiClient, PersonalApiError, PROFILE_PATH, TOKEN_PATH


def jwt(expires=None):
    payload = base64.urlsafe_b64encode(json.dumps({"exp": expires or time.time() + 3600}).encode()).decode().rstrip("=")
    return f"header.{payload}.signature"


def response(status=200, data=None, *, raw=None, headers=None):
    result = requests.Response()
    result.status_code = status
    result._content = raw if raw is not None else json.dumps(data).encode()
    result._content_consumed = True
    result.headers.update(headers or {})
    return result


@pytest.fixture
def client():
    instance = PersonalApiClient("synthetic-key", china=True)
    instance._session.request = Mock()
    yield instance
    instance.close()


def test_region_token_exchange_cache_and_raw_data(client):
    token = jwt()
    data = {"zero": 0, "missing": None, "unknown": [1, 2]}
    client._session.request.side_effect = [response(raw=token.encode()), response(data=data)]
    assert client.get(PROFILE_PATH) == data
    assert client.get(PROFILE_PATH) == data
    assert client._session.request.call_count == 2
    issue, get = client._session.request.call_args_list
    assert issue.args == ("POST", "https://personal.connectapi.garmin.cn" + TOKEN_PATH)
    assert issue.kwargs["headers"]["Authorization"] == "ApiKey synthetic-key"
    assert get.kwargs["headers"]["Authorization"] == f"Bearer {token}"
    assert get.kwargs["timeout"] == (5, 15)
    assert get.kwargs["allow_redirects"] is False
    assert "synthetic-key" not in repr(client)


def test_401_renews_once_and_only_in_selected_region(client):
    client._session.request.side_effect = [
        response(raw=jwt().encode()), response(401),
        response(raw=jwt().encode()), response(data={"ok": True}),
    ]
    assert client.get(PROFILE_PATH) == {"ok": True}
    assert [call.args[0] for call in client._session.request.call_args_list] == ["POST", "GET", "POST", "GET"]
    assert all("garmin.cn/" in call.args[1] for call in client._session.request.call_args_list)


def test_repeated_401_does_not_loop(client):
    client._session.request.side_effect = [
        response(raw=jwt().encode()), response(401), response(raw=jwt().encode()), response(401),
    ]
    with pytest.raises(PersonalApiError, match="renewed token"):
        client.get(PROFILE_PATH)
    assert client._session.request.call_count == 4


@pytest.mark.parametrize("status", [302, 403, 404, 429, 503])
def test_errors_are_sanitized_and_not_retried(client, status):
    client._session.request.side_effect = [
        response(raw=jwt().encode()), response(status, raw=b"synthetic-secret-remote-body"),
    ]
    with pytest.raises(PersonalApiError) as error:
        client.get(PROFILE_PATH)
    assert str(status) in str(error.value)
    assert "synthetic-secret" not in str(error.value)
    assert client._session.request.call_count == 2
    if status == 429:
        with pytest.raises(PersonalApiError, match="rate limit"):
            client.get("/sleep-service/sleep/dailySleep", {"date": "2026-11-17"})
        assert client._session.request.call_count == 2


def test_token_exchange_429_is_also_throttled(client):
    client._session.request.return_value = response(429, headers={"Retry-After": "120"})
    with pytest.raises(PersonalApiError, match="120 seconds"):
        client.get(PROFILE_PATH)
    with pytest.raises(PersonalApiError, match="rate limit"):
        client.get(PROFILE_PATH)
    assert client._session.request.call_count == 1


def test_expiring_token_is_renewed_before_read(client):
    client._token, client._expires_at = "old-token", time.time() + 10
    client._session.request.side_effect = [response(raw=jwt().encode()), response(data=[])]
    assert client.get(PROFILE_PATH) == []
    assert client._session.request.call_args_list[0].args[0] == "POST"


@pytest.mark.parametrize("raw", [b"invalid-jwt", b"header.e30.signature", jwt(1).encode()])
def test_invalid_token_is_not_sent_to_data_endpoint(client, raw):
    client._session.request.return_value = response(raw=raw)
    with pytest.raises(PersonalApiError, match="invalid or expired"):
        client.get(PROFILE_PATH)
    assert client._session.request.call_count == 1


def test_connection_errors_do_not_expose_request_secrets(client):
    client._session.request.side_effect = requests.Timeout("synthetic-secret")
    with pytest.raises(PersonalApiError, match="timed out") as error:
        client.get(PROFILE_PATH)
    assert "synthetic-secret" not in str(error.value)


@pytest.mark.parametrize("body, expected", [(b"", None), (b"null", None), (b"[]", []), (b"0", 0)])
def test_empty_and_null_responses_are_preserved(client, body, expected):
    client._session.request.side_effect = [response(raw=jwt().encode()), response(raw=body)]
    assert client.get(PROFILE_PATH) == expected


def test_invalid_json_is_not_cached(client):
    client._session.request.side_effect = [response(raw=jwt().encode()), response(raw=b"<html>secret</html>"), response(data=[])]
    with pytest.raises(PersonalApiError, match="invalid JSON"):
        client.get(PROFILE_PATH)
    assert client.get(PROFILE_PATH) == []


def test_parallel_reads_share_one_token_refresh(client):
    client._session.request.side_effect = [response(raw=jwt().encode()), response(data={"ok": True})]
    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(client.get, [PROFILE_PATH, PROFILE_PATH]))
    assert results == [{"ok": True}, {"ok": True}]
    assert client._session.request.call_count == 2


@pytest.mark.parametrize("path", ["https://evil.example/data", "//evil.example", "/../data", TOKEN_PATH])
def test_rejects_non_data_paths_before_network(client, path):
    with pytest.raises(ValueError):
        client.get(path)
    client._session.request.assert_not_called()


def test_global_does_not_use_china_or_custom_host(monkeypatch):
    monkeypatch.setenv("GARMIN_PERSONAL_API_BASE_URL", "https://evil.example")
    instance = PersonalApiClient("synthetic-key")
    assert instance.base_url == "https://personal.connectapi.garmin.com"
    instance.close()


def test_cache_expires(client, monkeypatch):
    clock = Mock()
    clock.time.side_effect = time.time
    clock.monotonic.return_value = 100
    monkeypatch.setattr(personal_api, "time", clock)
    client._session.request.side_effect = [response(raw=jwt().encode()), response(data=1), response(data=2)]
    assert client.get(PROFILE_PATH) == 1
    clock.monotonic.return_value = 161
    assert client.get(PROFILE_PATH) == 2
    assert client._session.request.call_count == 3


def test_key_sources_are_explicit_and_region_paths_differ(monkeypatch, tmp_path):
    monkeypatch.delenv("GARMIN_PERSONAL_API_KEY", raising=False)
    monkeypatch.delenv("GARMIN_PERSONAL_API_KEY_FILE", raising=False)
    monkeypatch.setattr(config.Path, "home", lambda: tmp_path)
    monkeypatch.setenv("GARMIN_IS_CN", "true")
    china_path = config.personal_key_path()
    monkeypatch.setenv("GARMIN_IS_CN", "false")
    assert china_path != config.personal_key_path()
    monkeypatch.setenv("GARMIN_PERSONAL_API_KEY", "")
    with pytest.raises(ValueError, match="non-empty"):
        config.read_personal_key()
    monkeypatch.setenv("GARMIN_PERSONAL_API_KEY_FILE", str(tmp_path / "missing.key"))
    with pytest.raises(ValueError, match="only provide one"):
        config.read_personal_key()


@pytest.mark.parametrize("key", ["", "secret\nvalue", "secret\x00value", "密钥", "x" * 32769])
def test_invalid_keys_are_rejected_without_exposing_them(key):
    with pytest.raises(ValueError, match="printable ASCII") as error:
        PersonalApiClient(key)
    if key:
        assert key not in str(error.value)


def test_oversize_token_response_is_rejected(client):
    client._session.request.return_value = response(raw=b"x" * 32769)
    with pytest.raises(PersonalApiError, match="size or read time limit"):
        client.get(PROFILE_PATH)
