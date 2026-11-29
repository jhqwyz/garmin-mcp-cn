"""Tunnel keys are saved safely and never passed in command arguments."""
from unittest.mock import Mock
import shlex
import pytest
from garmin_mcp import web_cli


@pytest.fixture
def no_tunnel_key_env(monkeypatch):
    monkeypatch.delenv("CONTROL_PLANE_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)


def test_entered_key_is_saved_and_reused_on_linux(monkeypatch, tmp_path, no_tunnel_key_env):
    monkeypatch.setattr(web_cli.sys, "platform", "linux")
    monkeypatch.setenv("HOME", str(tmp_path))
    prompt = Mock(return_value=" synthetic-api-key ")
    monkeypatch.setattr(web_cli.getpass, "getpass", prompt)

    assert web_cli.tunnel_environment()["CONTROL_PLANE_API_KEY"] == "synthetic-api-key"
    assert web_cli.tunnel_environment()["CONTROL_PLANE_API_KEY"] == "synthetic-api-key"
    prompt.assert_called_once()
    path = web_cli.saved_key_path("garmin-cn")
    assert path.read_text() == "synthetic-api-key"
    assert path.stat().st_mode & 0o777 == 0o600
    assert path.parent.stat().st_mode & 0o777 == 0o700


def test_keys_are_saved_per_profile_and_can_be_replaced(monkeypatch, tmp_path, no_tunnel_key_env):
    monkeypatch.setattr(web_cli.sys, "platform", "linux")
    monkeypatch.setenv("HOME", str(tmp_path))
    prompt = Mock(side_effect=["first-key", "second-key", "replacement-key", ""])
    monkeypatch.setattr(web_cli.getpass, "getpass", prompt)

    assert web_cli.tunnel_environment("first")["CONTROL_PLANE_API_KEY"] == "first-key"
    assert web_cli.tunnel_environment("second")["CONTROL_PLANE_API_KEY"] == "second-key"
    monkeypatch.setenv("CONTROL_PLANE_API_KEY", "temporary-key")
    assert web_cli.tunnel_environment("first", new_key=True)["CONTROL_PLANE_API_KEY"] == "replacement-key"
    with pytest.raises(ValueError):
        web_cli.tunnel_environment("first", new_key=True)
    monkeypatch.delenv("CONTROL_PLANE_API_KEY")
    assert web_cli.tunnel_environment("first")["CONTROL_PLANE_API_KEY"] == "replacement-key"
    assert web_cli.tunnel_environment("second")["CONTROL_PLANE_API_KEY"] == "second-key"
    assert web_cli.saved_key_path("first").stat().st_mode & 0o777 == 0o600


def test_environment_keys_override_but_do_not_change_saved_key(monkeypatch, tmp_path, no_tunnel_key_env):
    monkeypatch.setattr(web_cli.sys, "platform", "linux")
    monkeypatch.setenv("HOME", str(tmp_path))
    web_cli.save_tunnel_key("garmin-cn", "saved-key")
    monkeypatch.setenv("CONTROL_PLANE_API_KEY", "control-key")
    monkeypatch.setenv("OPENAI_API_KEY", "openai-key")

    assert web_cli.tunnel_environment()["CONTROL_PLANE_API_KEY"] == "control-key"
    monkeypatch.delenv("CONTROL_PLANE_API_KEY")
    assert web_cli.tunnel_environment()["CONTROL_PLANE_API_KEY"] == "openai-key"
    assert web_cli.saved_key_path("garmin-cn").read_text() == "saved-key"


def test_failed_file_replacement_preserves_the_old_key(monkeypatch, tmp_path):
    monkeypatch.setattr(web_cli.sys, "platform", "linux")
    monkeypatch.setenv("HOME", str(tmp_path))
    web_cli.save_tunnel_key("garmin-cn", "saved-key")
    monkeypatch.setattr(web_cli.os, "replace", Mock(side_effect=PermissionError()))

    with pytest.raises(web_cli.KeyStorageError):
        web_cli.save_tunnel_key("garmin-cn", "replacement-key")
    path = web_cli.saved_key_path("garmin-cn")
    assert path.read_text() == "saved-key"
    assert list(path.parent.iterdir()) == [path]


def test_macos_keychain_saves_and_reuses_key_without_argv(monkeypatch, no_tunnel_key_env):
    monkeypatch.setattr(web_cli.sys, "platform", "darwin")
    prompt = Mock(return_value="synthetic-api-key")
    monkeypatch.setattr(web_cli.getpass, "getpass", prompt)
    security = Mock(side_effect=[
        Mock(returncode=44), Mock(returncode=0), Mock(returncode=0, stdout="synthetic-api-key\n"),
    ])
    monkeypatch.setattr(web_cli.subprocess, "run", security)

    assert web_cli.tunnel_environment("my-profile")["CONTROL_PLANE_API_KEY"] == "synthetic-api-key"
    assert web_cli.tunnel_environment("my-profile")["CONTROL_PLANE_API_KEY"] == "synthetic-api-key"
    prompt.assert_called_once()
    for call in security.call_args_list:
        assert "synthetic-api-key" not in " ".join(call.args[0])
    assert security.call_args_list[0].args[0][-3:] == ["-a", "my-profile", "-w"]
    save = security.call_args_list[1]
    assert save.args[0] == ["/usr/bin/security", "-q", "-i"]
    assert "synthetic-api-key" not in save.kwargs["input"]
    assert "synthetic-api-key".encode().hex() in save.kwargs["input"]


@pytest.mark.parametrize("failure_call", [0, 1])
def test_keychain_errors_do_not_silently_fall_back(monkeypatch, no_tunnel_key_env, failure_call):
    monkeypatch.setattr(web_cli.sys, "platform", "darwin")
    prompt = Mock(return_value="synthetic-api-key")
    monkeypatch.setattr(web_cli.getpass, "getpass", prompt)
    results = [Mock(returncode=1)] if failure_call == 0 else [Mock(returncode=44), Mock(returncode=1)]
    monkeypatch.setattr(web_cli.subprocess, "run", Mock(side_effect=results))

    with pytest.raises(web_cli.KeyStorageError, match="macOS Keychain"):
        web_cli.tunnel_environment()
    assert prompt.call_count == failure_call


def test_tunnel_environment_does_not_forward_garmin_password(monkeypatch):
    monkeypatch.setenv("CONTROL_PLANE_API_KEY", "synthetic-api-key")
    monkeypatch.setenv("GARMIN_PASSWORD", "synthetic-password")
    monkeypatch.setenv("GARMIN_PASSWORD_FILE", "/unused")
    env = web_cli.tunnel_environment()
    assert env["CONTROL_PLANE_API_KEY"] == "synthetic-api-key"
    assert "GARMIN_PASSWORD" not in env and "GARMIN_PASSWORD_FILE" not in env


def test_setup_configures_checks_then_runs_with_one_key(monkeypatch):
    monkeypatch.setenv("CONTROL_PLANE_API_KEY", "synthetic-api-key")
    monkeypatch.setattr("sys.argv", ["garmin-mcp-web", "setup", "--china", "--tunnel-id", "tunnel_test", "--tunnel-client", "/fake/tunnel-client"])
    monkeypatch.setattr(web_cli, "validate_tokens", lambda _: (True, ""))
    run = Mock(return_value=Mock(returncode=0))
    monkeypatch.setattr(web_cli.subprocess, "run", run)
    with pytest.raises(SystemExit) as exit_info:
        web_cli.main()
    assert exit_info.value.code == 0
    assert [call.args[0][1] for call in run.call_args_list] == ["init", "doctor", "run"]
    for call in run.call_args_list:
        assert "synthetic-api-key" not in " ".join(call.args[0])
        assert call.kwargs["env"]["CONTROL_PLANE_API_KEY"] == "synthetic-api-key"
    init_command = run.call_args_list[0].args[0]
    assert "--china" in init_command[init_command.index("--mcp-command") + 1]


def test_failed_diagnostic_does_not_start_the_tunnel(monkeypatch):
    monkeypatch.setenv("CONTROL_PLANE_API_KEY", "synthetic-api-key")
    monkeypatch.setattr("sys.argv", ["garmin-mcp-web", "setup", "--tunnel-id", "tunnel_test", "--tunnel-client", "/fake/client"])
    monkeypatch.setattr(web_cli, "validate_tokens", lambda _: (True, ""))
    run = Mock(side_effect=[Mock(returncode=0), Mock(returncode=1)])
    monkeypatch.setattr(web_cli.subprocess, "run", run)
    with pytest.raises(SystemExit) as exit_info:
        web_cli.main()
    assert exit_info.value.code == 1
    assert run.call_count == 2


def test_run_passes_profile_and_new_key_flag(monkeypatch):
    monkeypatch.setattr("sys.argv", ["garmin-mcp-web", "run", "--profile", "other", "--new-key", "--tunnel-client", "/fake/client"])
    monkeypatch.setattr(web_cli, "validate_tokens", lambda _: (True, ""))
    environment = Mock(return_value={})
    monkeypatch.setattr(web_cli, "tunnel_environment", environment)
    monkeypatch.setattr(web_cli.subprocess, "run", Mock(return_value=Mock(returncode=0)))
    with pytest.raises(SystemExit) as exit_info:
        web_cli.main()
    assert exit_info.value.code == 0
    environment.assert_called_once_with("other", True)


def test_personal_setup_pins_provider_and_key_file_in_child_command(monkeypatch, tmp_path):
    monkeypatch.setenv("CONTROL_PLANE_API_KEY", "synthetic-tunnel-key")
    monkeypatch.delenv("GARMIN_PERSONAL_API_KEY", raising=False)
    path = tmp_path / "private folder" / "cn.key"
    monkeypatch.setattr("sys.argv", ["garmin-mcp-web", "configure", "--china", "--provider", "personal", "--api-key-file", str(path), "--tunnel-id", "tunnel_test", "--tunnel-client", "/fake/client"])
    verify = Mock(return_value=True)
    monkeypatch.setattr(web_cli, "authenticate_personal", verify)
    monkeypatch.setattr(web_cli, "validate_tokens", Mock(side_effect=AssertionError("must not use native tokens")))
    run = Mock(return_value=Mock(returncode=0))
    monkeypatch.setattr(web_cli.subprocess, "run", run)
    with pytest.raises(SystemExit) as exit_info:
        web_cli.main()
    assert exit_info.value.code == 0
    verify.assert_called_once_with(verify=True)
    command = run.call_args.args[0]
    assert "--force" in command
    child = shlex.split(command[command.index("--mcp-command") + 1])
    assert child[child.index("--provider") + 1] == "personal"
    assert child[child.index("--api-key-file") + 1] == str(path)
    assert "--token-path" not in child


def test_personal_environment_key_never_appears_in_command(monkeypatch):
    monkeypatch.setenv("GARMIN_PERSONAL_API_KEY", "synthetic-personal-secret")
    command = web_cli.server_command("/unused", True, "personal")
    assert "synthetic-personal-secret" not in command
    assert "--api-key-file" not in command
    monkeypatch.setenv("CONTROL_PLANE_API_KEY", "synthetic-tunnel-key")
    assert web_cli.tunnel_environment()["GARMIN_PERSONAL_API_KEY"] == "synthetic-personal-secret"


def test_run_uses_saved_mcp_command_without_redundant_garmin_login(monkeypatch):
    monkeypatch.setattr("sys.argv", ["garmin-mcp-web", "run", "--tunnel-client", "/fake/client"])
    monkeypatch.setattr(web_cli, "validate_tokens", Mock(side_effect=AssertionError("must use saved provider")))
    monkeypatch.setattr(web_cli, "authenticate_personal", Mock(side_effect=AssertionError("must not exchange another token")))
    monkeypatch.setattr(web_cli, "tunnel_environment", lambda *args: {})
    run = Mock(return_value=Mock(returncode=0))
    monkeypatch.setattr(web_cli.subprocess, "run", run)
    with pytest.raises(SystemExit) as exit_info:
        web_cli.main()
    assert exit_info.value.code == 0
    assert run.call_args.args[0] == ["/fake/client", "run", "--profile", "garmin-cn"]
