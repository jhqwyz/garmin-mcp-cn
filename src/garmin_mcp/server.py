"""Read-only MCP server with native Garmin authentication."""
import argparse
import asyncio
from functools import wraps
import os
import sys
import threading
from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations
from garminconnect import Garmin
from garmin_mcp.config import is_china, read_secret, auth_error_message, get_provider, read_personal_key
from garmin_mcp.personal_api import PersonalApiClient
from garmin_mcp.token_utils import get_token_path
from garmin_mcp.read_only import READ_ONLY_TOOLS
from garmin_mcp import (
    activity_management, health_wellness, user_profile, devices,
    gear_management, weight_management, challenges, training,
    workouts, workout_templates, data_management, womens_health,
)

MODULES = (
    activity_management, health_wellness, user_profile, devices,
    gear_management, weight_management, challenges, training,
    workouts, data_management, womens_health,
)


class ReadOnlyRegistrar:
    """Expose only reviewed read tools, without modifying inherited modules."""
    def __init__(self, app: FastMCP):
        self.app = app
        self._lock = threading.Lock()

    def tool(self, *args, **kwargs):
        def register(function):
            if function.__name__ not in READ_ONLY_TOOLS:
                return function
            options = dict(kwargs)
            # Existing tools return JSON text; do not wrap it in a second schema.
            options.setdefault("structured_output", False)
            options["annotations"] = ToolAnnotations(
                readOnlyHint=True, destructiveHint=False,
                idempotentHint=True, openWorldHint=True,
            )
            @wraps(function)
            async def invoke(*fn_args, **fn_kwargs):
                def run():
                    # Inherited async tools call synchronous requests; isolate the
                    # blocking work and serialize the shared Garmin login/session.
                    with self._lock:
                        return asyncio.run(function(*fn_args, **fn_kwargs))
                return await asyncio.to_thread(run)
            return self.app.tool(*args, **options)(invoke)
        return register


def get_mfa() -> str:
    raise RuntimeError("Run garmin-mcp-auth interactively before starting the server")


def init_api(email=None, password=None, token_path: str | None = None, *, provider: str | None = None):
    try:
        if (provider or get_provider()) == "personal":
            # Lazy token exchange: discovery can start even if Garmin is unavailable.
            return PersonalApiClient(read_personal_key(), china=is_china())
        client = Garmin(
            email=email, password=password, is_cn=is_china(), prompt_mfa=get_mfa,
        )
        client.login(token_path or get_token_path())
        return client
    except Exception as error:
        if (provider or os.getenv("GARMIN_PROVIDER")) == "personal":
            print("Could not load Personal API Key. Run garmin-mcp-auth --provider personal for the selected region.", file=sys.stderr)
        else:
            print(auth_error_message(error), file=sys.stderr)
            print("Run garmin-mcp-auth --china for a China account.", file=sys.stderr)
        return None


def create_app(client, *, host="127.0.0.1", port=8000) -> FastMCP:
    personal = isinstance(client, PersonalApiClient)
    app = FastMCP(
        "Garmin Connect China (read-only)",
        instructions=(
            "Read-only Garmin data access. First identify the requested dates and metrics. "
            "Prefer summary tools for trends, and detailed data when needed. "
            + ("Personal API returns original Garmin fields; daily stats use a V2 data envelope. "
               "Activity lists are paginated; follow start/limit before claiming full coverage. "
               "Only listed tools are supported; no training readiness/status or full respiration curve. "
               if personal else "")
            + "Missing records "
            "and failed queries are unavailable data, not zero. Sleep timestamps ending GMT "
            "are UTC; convert to the user's timezone, usually Asia/Shanghai for China accounts. "
            "Separate recorded measurements, Garmin estimates and your own inferences. "
            "Read data only for the dates and purposes requested by the user."
        ),
        host=host, port=port, stateless_http=True, json_response=True,
    )
    if personal:
        from garmin_mcp.personal_tools import register_tools
        register_tools(app, client)
        return app
    registrar = ReadOnlyRegistrar(app)
    for module in MODULES:
        module.configure(client)
        module.register_tools(registrar)
    workout_templates.register_resources(app)
    return app


def main():
    parser = argparse.ArgumentParser(description="Read-only Garmin MCP server")
    parser.add_argument("--transport", choices=("stdio", "streamable-http"), default="stdio")
    parser.add_argument("--host", choices=("127.0.0.1", "::1"), default="127.0.0.1", help="Loopback only; use Secure MCP Tunnel for ChatGPT web")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--token-path")
    parser.add_argument("--provider", choices=("connect", "personal"), default=get_provider())
    parser.add_argument("--api-key-file", help="Local Personal API Key file; never pass a Key in argv")
    region = parser.add_mutually_exclusive_group()
    region.add_argument("--china", action="store_true")
    region.add_argument("--global", dest="global_region", action="store_true")
    args = parser.parse_args()
    if args.china:
        os.environ["GARMIN_IS_CN"] = "true"
    elif args.global_region:
        os.environ["GARMIN_IS_CN"] = "false"
    if args.api_key_file:
        os.environ["GARMIN_PERSONAL_API_KEY_FILE"] = args.api_key_file
    if not 1 <= args.port <= 65535:
        parser.error("Port must be between 1 and 65535")
    client = init_api(provider="personal") if args.provider == "personal" else init_api(
        read_secret("GARMIN_EMAIL"), read_secret("GARMIN_PASSWORD"), args.token_path, provider="connect",
    )
    if client is None:
        raise SystemExit(1)
    app = create_app(client, host=args.host, port=args.port)
    try:
        app.run(transport=args.transport)
    finally:
        if isinstance(client, PersonalApiClient):
            client.close()
