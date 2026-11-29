"""Install the official OpenAI tunnel binary, verifying GitHub's asset SHA-256."""
import hashlib
import json
import os
from pathlib import Path
import platform
import subprocess
import tempfile
from zipfile import ZipFile

RELEASE_API = "https://api.github.com/repos/openai/tunnel-client/releases/latest"


def platform_asset_suffix() -> str:
    system = {"Darwin": "darwin", "Linux": "linux"}.get(platform.system())
    machine = {"arm64": "arm64", "aarch64": "arm64", "x86_64": "amd64", "AMD64": "amd64"}.get(platform.machine())
    if not system or not machine:
        raise RuntimeError("This installer supports macOS and Linux on arm64/amd64")
    return f"-{system}-{machine}.zip"


def main():
    target = Path(__file__).resolve().parents[1] / ".bin" / "tunnel-client"
    print("正在查询 GitHub 上的官方 tunnel-client 版本…", flush=True)
    # macOS curl avoids the Python TLS handshake timeout seen on this network.
    curl = ["curl", "--fail", "--location", "--show-error", "--connect-timeout", "15",
            "--max-time", "300", "--retry", "2", "--proto", "=https", "--proto-redir", "=https"]
    release = json.loads(subprocess.check_output([
        *curl, "--silent", "--max-time", "45", "--user-agent", "garmin-mcp-web-installer", RELEASE_API,
    ]))
    suffix = platform_asset_suffix()
    matches = [a for a in release["assets"] if a["name"].startswith("tunnel-client-v") and a["name"].endswith(suffix)]
    if len(matches) != 1:
        raise RuntimeError("Could not identify exactly one official tunnel-client binary")
    asset = matches[0]
    digest = asset.get("digest", "")
    if not digest.startswith("sha256:"):
        raise RuntimeError("The official release asset has no SHA-256 digest")
    download = asset["browser_download_url"]
    if not download.startswith("https://github.com/openai/tunnel-client/releases/download/"):
        raise RuntimeError("Unexpected release download URL")
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="garmin-tunnel-install-") as temporary:
        archive = Path(temporary) / "client.zip"
        print(f"正在下载 {asset['name']}（{asset['size'] / 1024 / 1024:.1f} MB）…", flush=True)
        subprocess.run([*curl, "--progress-bar", "--output", str(archive), download], check=True)
        print("正在校验 SHA-256 并安装…", flush=True)
        with archive.open("rb") as source:
            actual = hashlib.file_digest(source, "sha256").hexdigest()
        if actual != digest.removeprefix("sha256:"):
            raise RuntimeError("Release checksum mismatch; installation stopped")
        with ZipFile(archive) as zipped:
            names = [n for n in zipped.namelist() if Path(n).name == "tunnel-client"]
            if len(names) != 1:
                raise RuntimeError("Could not identify the binary inside the verified archive")
            payload = zipped.read(names[0])
        # Extract only the binary to a fixed path; never extract archive paths.
        temporary_binary = target.with_name(".tunnel-client-installing")
        with temporary_binary.open("wb") as output:
            output.write(payload)
        temporary_binary.chmod(0o755)
        os.replace(temporary_binary, target)
    print(f"Installed official tunnel-client {release['tag_name']} at {target}")


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as error:
        raise SystemExit("GitHub 下载失败，请检查网络或代理后重新运行安装脚本。") from error
