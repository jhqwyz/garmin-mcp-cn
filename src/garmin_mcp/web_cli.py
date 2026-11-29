"""Connect a private Garmin stdio server through OpenAI's official tunnel client."""
import argparse
import getpass
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from garmin_mcp.config import is_china, get_provider, personal_key_path
from garmin_mcp.auth_cli import authenticate_personal
from garmin_mcp.token_utils import get_token_path, validate_tokens

KEYCHAIN_SERVICE = "garmin-mcp-openai-tunnel"


class KeyStorageError(Exception):
    pass


def server_command(token_path: str, china: bool, provider: str = "connect") -> str:
    command = [
        sys.executable, "-m", "garmin_mcp",
        "--china" if china else "--global",
        "--provider", provider,
    ]
    if provider == "personal":
        if not os.getenv("GARMIN_PERSONAL_API_KEY"):
            command += ["--api-key-file", str(personal_key_path().absolute())]
    else:
        command += ["--token-path", str(Path(token_path).expanduser())]
    return shlex.join(command)


def saved_key_path(profile: str) -> Path:
    return Path.home() / ".config" / "garmin-mcp" / "tunnel-keys" / f"{profile}.key"


def load_tunnel_key(profile: str) -> str | None:
    if sys.platform == "darwin":
        try:
            result = subprocess.run(
                ["/usr/bin/security", "find-generic-password", "-s", KEYCHAIN_SERVICE, "-a", profile, "-w"],
                capture_output=True, text=True, check=False,
            )
        except OSError as error:
            raise KeyStorageError("Could not access macOS Keychain.") from error
        if result.returncode == 44:
            return None
        if result.returncode:
            raise KeyStorageError("Could not read the tunnel key. Unlock macOS Keychain and allow access.")
        return result.stdout.rstrip("\n") or None
    try:
        return saved_key_path(profile).read_text(encoding="utf-8").strip() or None
    except FileNotFoundError:
        return None
    except OSError as error:
        raise KeyStorageError("Could not read the saved tunnel key. Check ~/.config/garmin-mcp permissions.") from error


def save_tunnel_key(profile: str, key: str) -> None:
    if sys.platform == "darwin":
        command = shlex.join([
            "add-generic-password", "-U", "-s", KEYCHAIN_SERVICE, "-a", profile,
            "-X", key.encode("utf-8").hex(),
        ])
        try:
            result = subprocess.run(
                ["/usr/bin/security", "-q", "-i"], input=command + "\n",
                capture_output=True, text=True, check=False,
            )
        except OSError as error:
            raise KeyStorageError("Could not access macOS Keychain.") from error
        if result.returncode:
            raise KeyStorageError("Could not save the tunnel key. Unlock macOS Keychain and allow access.")
        return
    path = saved_key_path(profile)
    try:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd, temporary = tempfile.mkstemp(prefix=".tunnel-key-", dir=path.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as output:
                output.write(key)
            os.replace(temporary, path)
        finally:
            Path(temporary).unlink(missing_ok=True)
    except OSError as error:
        raise KeyStorageError("Could not save the tunnel key. Check ~/.config/garmin-mcp permissions.") from error


def tunnel_environment(profile: str = "garmin-cn", new_key: bool = False) -> dict[str, str]:
    env = os.environ.copy()
    key = None if new_key else (env.get("CONTROL_PLANE_API_KEY") or env.get("OPENAI_API_KEY") or load_tunnel_key(profile))
    if not key:
        key = getpass.getpass("OpenAI API key for the MCP tunnel (hidden; saved for future runs): ").strip()
        if not key:
            raise ValueError("An OpenAI tunnel API key is required")
        save_tunnel_key(profile, key)
        print("OpenAI tunnel API key saved for future runs.")
    env["CONTROL_PLANE_API_KEY"] = key
    # Garmin authentication is complete; the tunnel's MCP child uses saved tokens.
    for name in ("GARMIN_PASSWORD", "GARMIN_PASSWORD_FILE", "GARMIN_EMAIL", "GARMIN_EMAIL_FILE"):
        env.pop(name, None)
    return env


def main():
    parser = argparse.ArgumentParser(description="Use a private Garmin MCP server in ChatGPT web")
    parser.add_argument("command", choices=("setup", "configure", "run", "doctor"), nargs="?", default="run")
    parser.add_argument("--profile", default="garmin-cn")
    parser.add_argument("--tunnel-id", help="A tunnel associated with your ChatGPT workspace")
    parser.add_argument("--tunnel-client", help="Path to the official OpenAI tunnel-client binary")
    parser.add_argument("--token-path")
    parser.add_argument("--provider", choices=("connect", "personal"), default=get_provider(), help="Provider to save during setup/configure; run/doctor use the saved MCP command")
    parser.add_argument("--api-key-file", help="Local Personal API Key file for setup/configure")
    parser.add_argument("--new-key", action="store_true", help="Enter and save a replacement tunnel API key")
    region = parser.add_mutually_exclusive_group()
    region.add_argument("--china", action="store_true")
    region.add_argument("--global", dest="global_region", action="store_true")
    args = parser.parse_args()
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", args.profile):
        parser.error("Profile must contain only letters, digits, dots, underscores and dashes")
    if args.command in {"setup", "configure"} and not args.tunnel_id:
        parser.error("setup/configure requires --tunnel-id")
    if args.china:
        os.environ["GARMIN_IS_CN"] = "true"
    elif args.global_region:
        os.environ["GARMIN_IS_CN"] = "false"
    else:
        os.environ.setdefault("GARMIN_IS_CN", "true")
    if args.api_key_file:
        os.environ["GARMIN_PERSONAL_API_KEY_FILE"] = args.api_key_file
    token_path = args.token_path or get_token_path()
    if args.command in {"setup", "configure"}:
        if args.provider == "personal":
            valid, error = authenticate_personal(verify=True), "Personal API connection could not be verified."
        else:
            valid, error = validate_tokens(token_path)
        if not valid:
            print(error, file=sys.stderr)
            raise SystemExit(1)
    binary = args.tunnel_client or shutil.which("tunnel-client")
    if not binary:
        parser.error("Install the official openai/tunnel-client binary first; see README.md")
    try:
        env = tunnel_environment(args.profile, args.new_key)
        if args.command in {"setup", "configure"}:
            command = [
                binary, "init", "--sample", "sample_mcp_stdio_local",
                "--profile", args.profile, "--tunnel-id", args.tunnel_id,
                "--health-listen-addr", "127.0.0.1:0",
                "--mcp-command", server_command(token_path, is_china(), args.provider),
            ]
            if args.command == "configure":
                command.append("--force")
        elif args.command == "doctor":
            command = [binary, "doctor", "--profile", args.profile, "--explain"]
        else:
            command = [binary, "run", "--profile", args.profile]
        # The API key is passed to the tunnel client through its environment, not argv/config.
        result = subprocess.run(command, env=env, check=False)
        if result.returncode or args.command != "setup":
            raise SystemExit(result.returncode)
        result = subprocess.run([binary, "doctor", "--profile", args.profile, "--explain"], env=env, check=False)
        if result.returncode:
            raise SystemExit(result.returncode)
        print("Keep this terminal and computer running while ChatGPT web uses Garmin.")
        result = subprocess.run([binary, "run", "--profile", args.profile], env=env, check=False)
        raise SystemExit(result.returncode)
    except (EOFError, KeyboardInterrupt):
        raise SystemExit(130)
    except KeyStorageError as error:
        print(error, file=sys.stderr)
        raise SystemExit(1)
    except (OSError, ValueError):
        print("Could not start the tunnel client. Check its path, API key and configuration.", file=sys.stderr)
        raise SystemExit(1)
