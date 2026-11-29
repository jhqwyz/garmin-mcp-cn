"""Native authentication, region selection and safe credential persistence."""
from pathlib import Path
from unittest.mock import Mock
import pytest
from garminconnect import GarminConnectAuthenticationError
from garmin_mcp import auth_cli


@pytest.fixture(autouse=True)
def isolated_environment(monkeypatch):
    for key in ("GARMIN_EMAIL", "GARMIN_EMAIL_FILE", "GARMIN_PASSWORD", "GARMIN_PASSWORD_FILE", "GARMIN_IS_CN", "GARMINTOKENS"):
        monkeypatch.delenv(key, raising=False)


def native_client(monkeypatch):
    instance = Mock(spec=["login", "get_full_name", "client"])
    instance.client = Mock(spec=["dump"])
    constructor = Mock(return_value=instance)
    monkeypatch.setattr(auth_cli, "Garmin", constructor)
    monkeypatch.setattr(auth_cli, "get_credentials", lambda: ("test@example.com", "synthetic-password"))
    return instance, constructor


def test_authenticate_uses_native_store_and_china_region(monkeypatch, tmp_path):
    monkeypatch.setenv("GARMIN_IS_CN", "true")
    monkeypatch.setenv("GARMINTOKENS", str(tmp_path))
    instance, constructor = native_client(monkeypatch)
    assert auth_cli.authenticate(str(tmp_path), force_reauth=True)
    assert constructor.call_args.kwargs["is_cn"] is True
    login_path = instance.login.call_args.args[0]
    assert login_path != str(tmp_path)
    assert not Path(login_path).exists()
    instance.client.dump.assert_called_once_with(str(tmp_path))
    instance.get_full_name.assert_called_once()


def test_failed_reauthentication_preserves_current_tokens(monkeypatch, tmp_path, capsys):
    saved = tmp_path / "garmin_tokens.json"
    saved.write_text("existing synthetic token")
    instance, _ = native_client(monkeypatch)
    instance.login.side_effect = GarminConnectAuthenticationError("synthetic-sensitive-value")
    assert not auth_cli.authenticate(str(tmp_path), force_reauth=True)
    assert saved.read_text() == "existing synthetic token"
    instance.client.dump.assert_not_called()
    captured = capsys.readouterr()
    assert "synthetic-sensitive-value" not in captured.out + captured.err


def test_valid_session_avoids_credential_prompt(monkeypatch, tmp_path):
    monkeypatch.setattr(auth_cli, "token_exists", lambda _: True)
    monkeypatch.setattr(auth_cli, "validate_tokens", lambda _: (True, ""))
    credentials = Mock()
    monkeypatch.setattr(auth_cli, "get_credentials", credentials)
    assert auth_cli.authenticate(str(tmp_path))
    credentials.assert_not_called()


def test_profile_failure_does_not_save_a_partial_session(monkeypatch, tmp_path):
    instance, _ = native_client(monkeypatch)
    instance.get_full_name.side_effect = RuntimeError("synthetic profile failure")
    assert not auth_cli.authenticate(str(tmp_path))
    instance.client.dump.assert_not_called()


def test_credentials_are_collected_interactively(monkeypatch):
    monkeypatch.setattr("builtins.input", lambda _: "test@example.com")
    monkeypatch.setattr(auth_cli.getpass, "getpass", lambda _: "synthetic-password")
    assert auth_cli.get_credentials() == ("test@example.com", "synthetic-password")


def test_conflicting_credential_sources_are_rejected(monkeypatch):
    monkeypatch.setenv("GARMIN_EMAIL", "test@example.com")
    monkeypatch.setenv("GARMIN_EMAIL_FILE", "/unused")
    with pytest.raises(ValueError, match="Must only provide one"):
        auth_cli.get_credentials()


def test_china_cli_selects_region_before_authentication(monkeypatch, tmp_path):
    monkeypatch.setattr("sys.argv", ["garmin-mcp-auth", "--china", "--token-path", str(tmp_path)])
    authenticate = Mock(return_value=True)
    monkeypatch.setattr(auth_cli, "authenticate", authenticate)
    with pytest.raises(SystemExit) as exit_info:
        auth_cli.main()
    assert exit_info.value.code == 0
    assert auth_cli.is_china()
    authenticate.assert_called_once_with(str(tmp_path), False)


def test_personal_key_is_verified_then_saved_privately(monkeypatch, tmp_path):
    path = tmp_path / "private" / "cn.key"
    monkeypatch.delenv("GARMIN_PERSONAL_API_KEY", raising=False)
    monkeypatch.setenv("GARMIN_PERSONAL_API_KEY_FILE", str(path))
    monkeypatch.setenv("GARMIN_IS_CN", "true")
    monkeypatch.setattr(auth_cli.getpass, "getpass", lambda _: "synthetic-personal-key")
    client = Mock()
    constructor = Mock(return_value=client)
    monkeypatch.setattr(auth_cli, "PersonalApiClient", constructor)
    assert auth_cli.authenticate_personal()
    constructor.assert_called_once_with("synthetic-personal-key", china=True)
    assert path.read_text().strip() == "synthetic-personal-key"
    assert path.stat().st_mode & 0o777 == 0o600
    assert path.parent.stat().st_mode & 0o777 == 0o700
    client.get.assert_called_once_with(auth_cli.PROFILE_PATH)
    client.close.assert_called_once()


def test_invalid_replacement_key_preserves_current_key(monkeypatch, tmp_path, capsys):
    path = tmp_path / "cn.key"
    path.write_text("existing-key")
    monkeypatch.setenv("GARMIN_PERSONAL_API_KEY_FILE", str(path))
    monkeypatch.setattr(auth_cli.getpass, "getpass", lambda _: "replacement-key")
    client = Mock()
    client.get.side_effect = auth_cli.PersonalApiError("Garmin denied access (403).")
    monkeypatch.setattr(auth_cli, "PersonalApiClient", Mock(return_value=client))
    assert not auth_cli.authenticate_personal(force_reauth=True)
    assert path.read_text() == "existing-key"
    assert "replacement-key" not in capsys.readouterr().err


def test_personal_verify_does_not_prompt_or_overwrite_key(monkeypatch, tmp_path):
    path = tmp_path / "cn.key"
    path.write_text("existing-key")
    monkeypatch.delenv("GARMIN_PERSONAL_API_KEY", raising=False)
    monkeypatch.setenv("GARMIN_PERSONAL_API_KEY_FILE", str(path))
    prompt = Mock(side_effect=AssertionError("must not prompt"))
    monkeypatch.setattr(auth_cli.getpass, "getpass", prompt)
    monkeypatch.setattr(auth_cli, "PersonalApiClient", Mock(return_value=Mock()))
    assert auth_cli.authenticate_personal(verify=True)
    assert path.read_text() == "existing-key"


def test_personal_cli_bypasses_native_authentication(monkeypatch):
    monkeypatch.setattr("sys.argv", ["garmin-mcp-auth", "--china", "--provider", "personal", "--verify"])
    verify = Mock(return_value=True)
    monkeypatch.setattr(auth_cli, "authenticate_personal", verify)
    with pytest.raises(SystemExit) as exit_info:
        auth_cli.main()
    assert exit_info.value.code == 0
    verify.assert_called_once_with(verify=True, force_reauth=False)
