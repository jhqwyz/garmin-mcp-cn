"""Credential-free process fixture used only by MCP transport tests."""
import argparse
from unittest.mock import Mock
from garmin_mcp.server import create_app
from garmin_mcp.personal_api import PersonalApiClient


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--transport", default="stdio")
    parser.add_argument("--provider", default="connect")
    args = parser.parse_args()
    if args.provider == "personal":
        client = PersonalApiClient("synthetic-key", china=True)
        client.get = Mock(return_value={"sleepTimeSeconds": 28800, "missing": None})
    else:
        client = Mock()
        client.get_sleep_data.return_value = {"dailySleepDTO": {"sleepTimeSeconds": 28800}}
    create_app(client).run(transport=args.transport)


if __name__ == "__main__":
    main()
