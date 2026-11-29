"""Initialize actual MCP transports and verify discovery and read-only calls."""
import json
import sys
from unittest.mock import Mock
import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from starlette.testclient import TestClient
from garmin_mcp.server import create_app
from garmin_mcp.read_only import READ_ONLY_TOOLS
from garmin_mcp.personal_api import PersonalApiClient, PersonalApiError


@pytest.mark.asyncio
@pytest.mark.timeout(20)
@pytest.mark.parametrize("provider", ["connect", "personal"])
async def test_stdio_initialization_discovery_and_sleep_query(provider):
    parameters = StdioServerParameters(command=sys.executable, args=["-m", "tests.fake_server", "--provider", provider])
    async with stdio_client(parameters) as (reader, writer):
        async with ClientSession(reader, writer) as session:
            initialization = await session.initialize()
            assert "Read-only Garmin" in initialization.instructions
            tools = await session.list_tools()
            if provider == "connect":
                assert {tool.name for tool in tools.tools} == READ_ONLY_TOOLS
            else:
                assert len(tools.tools) == 16
                assert "get_training_readiness" not in {t.name for t in tools.tools}
            result = await session.call_tool("get_sleep_summary", {"date": "2026-10-01"})
            assert not result.isError
            if provider == "connect":
                assert json.loads(result.content[0].text)["sleep_hours"] == 8
            else:
                assert json.loads(result.content[0].text) == {"sleepTimeSeconds": 28800, "missing": None}
            rejected = await session.call_tool("delete_weigh_ins", {"date": "2026-10-01"})
            assert rejected.isError


@pytest.mark.parametrize("provider", ["connect", "personal"])
def test_streamable_http_discovery_and_read_only_calls(provider):
    if provider == "personal":
        mock = PersonalApiClient("synthetic-key", china=True)
        mock.get = Mock(return_value={"sleepTimeSeconds": 28800, "missing": None})
    else:
        mock = Mock()
        mock.get_sleep_data.return_value = {"dailySleepDTO": {"sleepTimeSeconds": 28800}}
    app = create_app(mock)
    headers = {"Accept": "application/json, text/event-stream"}
    with TestClient(app.streamable_http_app(), base_url="http://127.0.0.1:8000") as client:
        initialized = client.post("/mcp", headers=headers, json={
            "jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "test", "version": "1"}},
        })
        assert initialized.status_code == 200
        listed = client.post("/mcp", headers=headers, json={"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
        assert listed.status_code == 200
        names = {tool["name"] for tool in listed.json()["result"]["tools"]}
        assert names == READ_ONLY_TOOLS if provider == "connect" else len(names) == 16
        sleep = client.post("/mcp", headers=headers, json={
            "jsonrpc": "2.0", "id": 3, "method": "tools/call",
            "params": {"name": "get_sleep_summary", "arguments": {"date": "2026-10-01"}},
        })
        payload = sleep.json()["result"]
        assert not payload.get("isError")
        if provider == "connect":
            assert json.loads(payload["content"][0]["text"])["sleep_hours"] == 8
        else:
            assert json.loads(payload["content"][0]["text"]) == {"sleepTimeSeconds": 28800, "missing": None}
            mock.get.side_effect = PersonalApiError("Garmin rate limit (429).")
            failed = client.post("/mcp", headers=headers, json={
                "jsonrpc": "2.0", "id": 5, "method": "tools/call",
                "params": {"name": "get_sleep_data", "arguments": {"date": "2026-11-17"}},
            })
            assert failed.json()["result"]["isError"]
        rejected = client.post("/mcp", headers=headers, json={
            "jsonrpc": "2.0", "id": 4, "method": "tools/call",
            "params": {"name": "delete_weigh_ins", "arguments": {"date": "2026-10-01"}},
        })
        assert rejected.json()["result"]["isError"]
    if provider == "personal":
        mock.close()
