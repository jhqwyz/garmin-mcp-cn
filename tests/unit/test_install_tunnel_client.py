"""Downloads must pass checksum verification before replacing a client."""
import hashlib
import importlib.util
import io
import json
from pathlib import Path
from zipfile import ZipFile

import pytest


@pytest.mark.parametrize("valid_checksum", [True, False])
def test_install_verifies_download_before_replacing_client(tmp_path, monkeypatch, valid_checksum):
    script = Path(__file__).resolve().parents[2] / "scripts" / "install_tunnel_client.py"
    spec = importlib.util.spec_from_file_location("tunnel_installer", script)
    installer = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(installer)
    monkeypatch.setattr(installer, "__file__", str(tmp_path / "scripts" / script.name))
    monkeypatch.setattr(installer, "platform_asset_suffix", lambda: "-darwin-arm64.zip")
    target = tmp_path / ".bin" / "tunnel-client"
    target.parent.mkdir()
    target.write_bytes(b"existing client")
    archive = io.BytesIO()
    with ZipFile(archive, "w") as zipped:
        zipped.writestr("bin/tunnel-client", b"verified client")
        zipped.writestr("../unwanted-file", b"do not extract")
    payload = archive.getvalue()
    digest = hashlib.sha256(payload if valid_checksum else b"wrong archive").hexdigest()
    release = {"tag_name": "v-test", "assets": [{
        "name": "tunnel-client-v-test-darwin-arm64.zip", "size": len(payload),
        "digest": f"sha256:{digest}",
        "browser_download_url": "https://github.com/openai/tunnel-client/releases/download/v-test/client.zip",
    }]}
    monkeypatch.setattr(installer.subprocess, "check_output", lambda _: json.dumps(release).encode())

    def download(command, *, check):
        assert check and "--proto-redir" in command
        Path(command[command.index("--output") + 1]).write_bytes(payload)

    monkeypatch.setattr(installer.subprocess, "run", download)
    if valid_checksum:
        installer.main()
        assert target.read_bytes() == b"verified client"
        assert target.stat().st_mode & 0o777 == 0o755
    else:
        with pytest.raises(RuntimeError, match="checksum mismatch"):
            installer.main()
        assert target.read_bytes() == b"existing client"
    assert not (tmp_path / "unwanted-file").exists()
