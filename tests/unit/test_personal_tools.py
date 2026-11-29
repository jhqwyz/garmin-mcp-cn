import json
import threading
from unittest.mock import Mock

import pytest
from mcp.server.fastmcp.exceptions import ToolError

from garmin_mcp.personal_api import PersonalApiClient, PersonalApiError
from garmin_mcp.server import create_app, init_api


@pytest.fixture
def client():
    instance = PersonalApiClient("synthetic-key", china=True)
    instance.get = Mock(return_value={"value": 0, "missing": None})
    yield instance
    instance.close()


async def test_discovery_and_no_unsupported_or_write_tools(client):
    app = create_app(client)
    tools = await app.list_tools()
    assert len(tools) == 16
    assert all(t.annotations.readOnlyHint and not t.annotations.destructiveHint for t in tools)
    assert not {"get_training_readiness", "get_training_status", "get_respiration_data", "delete_weigh_ins"} & {t.name for t in tools}
    with pytest.raises(ToolError):
        await app.call_tool("delete_weigh_ins", {"date": "2026-11-17"})


async def test_reads_run_off_event_loop_and_keep_raw_fields(client):
    main_thread = threading.get_ident()
    def get(path, params):
        assert threading.get_ident() != main_thread
        assert path == "/sleep-service/sleep/dailySleep"
        assert params == {"date": "2026-11-17"}
        return {"unknown": 0, "missing": None, "readings": [[1, 2]]}
    client.get.side_effect = get
    result = await create_app(client).call_tool("get_sleep_data", {"date": "2026-11-17"})
    assert json.loads(result[0].text) == {"unknown": 0, "missing": None, "readings": [[1, 2]]}


@pytest.mark.parametrize("name, arguments", [
    ("get_sleep_data", {"date": "2026-02-30"}),
    ("get_sleep_data", {"date": "20261117"}),
    ("get_hrv_data", {"date": "../../data"}),
    ("get_daily_steps", {"start_date": "2026-10-01", "end_date": "2026-10-29"}),
    ("get_daily_stress", {"start_date": "2026-11-17", "end_date": "2026-11-16"}),
    ("get_body_battery", {"start_date": "2026-10-01", "end_date": "2026-11-01"}),
    ("get_activities", {"start": -1}),
    ("get_activities", {"limit": 101}),
    ("get_activity", {"activity_id": "../profile"}),
    ("get_activity", {"activity_id": "9223372036854775808"}),
])
async def test_invalid_inputs_never_reach_garmin(client, name, arguments):
    with pytest.raises(ToolError):
        await create_app(client).call_tool(name, arguments)
    client.get.assert_not_called()


async def test_pagination_filters_and_int64_ids(client):
    app = create_app(client)
    await app.call_tool("get_activities_by_date", {
        "start_date": "2026-11-01", "end_date": "2026-11-17", "activity_type": "running", "start": 100, "limit": 50,
    })
    assert client.get.call_args.args[1] == {"startDate": "2026-11-01", "endDate": "2026-11-17", "activityType": "running", "start": 100, "limit": 50}
    await app.call_tool("get_activity", {"activity_id": "9007199254740993"})
    assert client.get.call_args.args[0] == "/activity-service/activity/9007199254740993"


async def test_api_failures_are_mcp_errors(client):
    client.get.side_effect = PersonalApiError("Garmin rate limit (429).")
    with pytest.raises(ToolError, match="429"):
        await create_app(client).call_tool("get_sleep_data", {"date": "2026-11-17"})


def test_startup_uses_key_without_password_login_or_network(monkeypatch):
    monkeypatch.setenv("GARMIN_PERSONAL_API_KEY", "synthetic-key")
    monkeypatch.delenv("GARMIN_PERSONAL_API_KEY_FILE", raising=False)
    monkeypatch.setenv("GARMIN_IS_CN", "true")
    native = Mock(side_effect=AssertionError("must not perform native login"))
    monkeypatch.setattr("garmin_mcp.server.Garmin", native)
    client = init_api(provider="personal")
    assert isinstance(client, PersonalApiClient)
    assert client.base_url.endswith("garmin.cn")
    assert client._token is None
    client.close()
