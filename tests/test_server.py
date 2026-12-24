from __future__ import annotations

import io
import os
import stat
import time
import zipfile
from pathlib import Path

import pytest

pytest.importorskip("fastapi")

from fastapi.testclient import TestClient  # noqa: E402

from komponist.server import ConfigError, ServerSettings, create_app  # noqa: E402
from komponist.server.bundle import BundleError, extract_bundle  # noqa: E402

TOKEN = "test-token-0123456789abcdef"
AUTH = {"Authorization": f"Bearer {TOKEN}"}


def make_zip(files: dict[str, str], *, symlink: str | None = None) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, text in files.items():
            archive.writestr(name, text)
        if symlink is not None:
            info = zipfile.ZipInfo(symlink)
            info.create_system = 3
            info.external_attr = (stat.S_IFLNK | 0o777) << 16
            archive.writestr(info, "../outside")
    return buffer.getvalue()


def settings_for(tmp_path: Path, **overrides) -> ServerSettings:
    values = {
        "token": TOKEN,
        "host": "127.0.0.1",
        "port": 8765,
        "data_dir": tmp_path / "data",
        "workers": 1,
        "max_active_jobs": 4,
        "max_upload_bytes": 1024 * 1024,
        "max_uncompressed_bytes": 2 * 1024 * 1024,
        "max_files": 50,
        "render_timeout": 10,
        "keep_jobs": 20,
    }
    values.update(overrides)
    return ServerSettings(**values)


@pytest.fixture()
def fake_lilypond(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    script = bin_dir / "lilypond"
    script.write_text(
        "#!/bin/sh\n"
        "if [ \"$1\" = \"--version\" ]; then echo 'LilyPond 2.26.0'; exit 0; fi\n"
        "out=''\n"
        "src=''\n"
        "while [ \"$#\" -gt 0 ]; do\n"
        "  case \"$1\" in\n"
        "    -o) shift; out=\"$1\" ;;\n"
        "    *) src=\"$1\" ;;\n"
        "  esac\n"
        "  shift\n"
        "done\n"
        "printf 'run\\n' >> \"$(dirname \"$0\")/count\"\n"
        "if grep -q KOMPONIST_FAIL \"$src\"; then\n"
        "  echo 'fake lilypond: error: syntax error' >&2\n"
        "  exit 1\n"
        "fi\n"
        "if grep -q KOMPONIST_SLEEP \"$src\"; then\n"
        "  sleep 0.5\n"
        "fi\n"
        "printf '%%PDF-1.4\\nfake pdf\\n' > \"$out.pdf\"\n",
        encoding="utf-8",
    )
    script.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}")
    return bin_dir


def wait_for_job(
    client: TestClient,
    job_id: str,
    *,
    timeout: float = 5.0,
) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        response = client.get(f"/v1/jobs/{job_id}", headers=AUTH)
        assert response.status_code == 200
        payload = response.json()
        if payload["status"] in ("done", "error"):
            return payload
        time.sleep(0.02)
    raise AssertionError(f"job {job_id} did not finish")


def test_settings_require_a_strong_token(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("KOMPONIST_SERVER_TOKEN", raising=False)
    monkeypatch.delenv("KOMPONIST_SERVER_TOKEN_FILE", raising=False)
    monkeypatch.setenv("KOMPONIST_SERVER_DATA", str(tmp_path / "data"))
    with pytest.raises(ConfigError, match="KOMPONIST_SERVER_TOKEN"):
        ServerSettings.from_env()
    monkeypatch.setenv("KOMPONIST_SERVER_TOKEN", "too-short")
    with pytest.raises(ConfigError, match="at least 16"):
        ServerSettings.from_env()
    token_file = tmp_path / "token"
    token_file.write_text(f"  {TOKEN}\n", encoding="utf-8")
    monkeypatch.delenv("KOMPONIST_SERVER_TOKEN")
    monkeypatch.setenv("KOMPONIST_SERVER_TOKEN_FILE", str(token_file))
    loaded = ServerSettings.from_env()
    assert loaded.token == TOKEN
    assert loaded.data_dir == tmp_path / "data"


def test_auth_is_required_on_all_api_routes(tmp_path: Path, fake_lilypond: Path) -> None:
    app = create_app(settings_for(tmp_path))
    with TestClient(app) as client:
        assert client.get("/healthz").status_code == 200
        bundle = make_zip({"main.ly": "\\version \"2.26.0\"\n"})
        headers = {"Content-Type": "application/zip"}
        assert client.post("/v1/render", content=bundle, headers=headers).status_code == 401
        assert (
            client.post(
                "/v1/render",
                content=bundle,
                headers={**headers, "Authorization": "Bearer wrong-token-0123456789"},
            ).status_code
            == 401
        )
        assert client.get("/v1/jobs/" + "a" * 32).status_code == 401
        assert client.get("/v1/jobs/" + "a" * 32 + "/pdf").status_code == 401


def test_render_job_round_trip_and_pdf_download(
    tmp_path: Path, fake_lilypond: Path
) -> None:
    app = create_app(settings_for(tmp_path))
    with TestClient(app) as client:
        bundle = make_zip({"main.ly": "\\version \"2.26.0\"\nmusic = { c1 }\n"})
        response = client.post(
            "/v1/render",
            content=bundle,
            headers={**AUTH, "Content-Type": "application/zip"},
        )
        assert response.status_code == 202
        submitted = response.json()
        assert submitted["status"] in ("queued", "running", "done")
        finished = wait_for_job(client, submitted["id"])
        assert finished["status"] == "done", finished
        assert finished["pdf_url"] == f"/v1/jobs/{submitted['id']}/pdf"
        assert finished["error"] is None
        pdf = client.get(finished["pdf_url"], headers=AUTH)
        assert pdf.status_code == 200
        assert pdf.headers["content-type"] == "application/pdf"
        assert pdf.headers["cache-control"] == "no-store"
        assert pdf.content.startswith(b"%PDF")
        assert (fake_lilypond / "count").read_text(encoding="utf-8").count("run") == 1


def test_main_may_live_in_a_subdirectory_and_includes_are_shipped(
    tmp_path: Path, fake_lilypond: Path
) -> None:
    app = create_app(settings_for(tmp_path))
    with TestClient(app) as client:
        bundle = make_zip(
            {
                "score/main.ly": '\\include "parts/vocal.ily"\n',
                "score/parts/vocal.ily": "vocal = { c1 }\n",
            }
        )
        response = client.post(
            "/v1/render?main=score/main.ly",
            content=bundle,
            headers={**AUTH, "Content-Type": "application/zip"},
        )
        assert response.status_code == 202
        assert wait_for_job(client, response.json()["id"])["status"] == "done"


def test_compile_failure_is_reported_on_the_job(tmp_path: Path, fake_lilypond: Path) -> None:
    app = create_app(settings_for(tmp_path))
    with TestClient(app) as client:
        bundle = make_zip({"main.ly": "KOMPONIST_FAIL\n"})
        response = client.post(
            "/v1/render",
            content=bundle,
            headers={**AUTH, "Content-Type": "application/zip"},
        )
        assert response.status_code == 202
        job_id = response.json()["id"]
        finished = wait_for_job(client, job_id)
        assert finished["status"] == "error"
        assert "syntax error" in finished["error"]
        assert finished["pdf_url"] is None
        assert client.get(f"/v1/jobs/{job_id}/pdf", headers=AUTH).status_code == 409


def test_same_bundle_hits_the_content_cache(tmp_path: Path, fake_lilypond: Path) -> None:
    app = create_app(settings_for(tmp_path))
    with TestClient(app) as client:
        bundle = make_zip({"main.ly": "same content\n"})
        headers = {**AUTH, "Content-Type": "application/zip"}
        first = client.post("/v1/render", content=bundle, headers=headers)
        assert first.status_code == 202
        assert wait_for_job(client, first.json()["id"])["status"] == "done"

        # Different zip metadata, identical tree: still a cache hit.
        second_bundle = make_zip({"main.ly": "same content\n"})
        second = client.post("/v1/render", content=second_bundle, headers=headers)
        assert second.status_code == 202
        assert second.json()["status"] == "done"
        assert (fake_lilypond / "count").read_text(encoding="utf-8").count("run") == 1


def test_queue_limit_returns_429(tmp_path: Path, fake_lilypond: Path) -> None:
    app = create_app(settings_for(tmp_path, max_active_jobs=1))
    with TestClient(app) as client:
        headers = {**AUTH, "Content-Type": "application/zip"}
        first = client.post(
            "/v1/render",
            content=make_zip({"main.ly": "KOMPONIST_SLEEP\n"}),
            headers=headers,
        )
        assert first.status_code == 202
        second = client.post(
            "/v1/render",
            content=make_zip({"main.ly": "another score\n"}),
            headers=headers,
        )
        assert second.status_code == 429
        assert wait_for_job(client, first.json()["id"])["status"] == "done"


def test_invalid_uploads_are_rejected(tmp_path: Path, fake_lilypond: Path) -> None:
    app = create_app(settings_for(tmp_path, max_files=3, max_upload_bytes=2048))
    with TestClient(app) as client:
        headers = {**AUTH, "Content-Type": "application/zip"}
        assert client.post("/v1/render", content=b"not a zip", headers=headers).status_code == 400
        assert (
            client.post(
                "/v1/render",
                content=make_zip({"../evil.ly": "x"}),
                headers=headers,
            ).status_code
            == 400
        )
        assert (
            client.post(
                "/v1/render",
                content=make_zip({"main.ly": "x"}, symlink="link.ly"),
                headers=headers,
            ).status_code
            == 400
        )
        assert (
            client.post(
                "/v1/render",
                content=make_zip({"other.ly": "x"}),
                headers=headers,
            ).status_code
            == 400
        )
        assert (
            client.post(
                "/v1/render",
                content=make_zip({f"f{i}.ly": "x" for i in range(4)}),
                headers=headers,
            ).status_code
            == 400
        )
        assert (
            client.post(
                "/v1/render?main=../main.ly",
                content=make_zip({"main.ly": "x"}),
                headers=headers,
            ).status_code
            == 400
        )
        assert (
            client.post(
                "/v1/render",
                content=b"x" * 4096,
                headers=headers,
            ).status_code
            == 413
        )
        assert (
            client.post(
                "/v1/render",
                content=make_zip({"main.ly": "x"}),
                headers={**AUTH, "Content-Type": "text/plain"},
            ).status_code
            == 415
        )
        assert client.get("/v1/jobs/not-a-job", headers=AUTH).status_code == 404


def test_extract_limit_applies_while_streaming(tmp_path: Path) -> None:
    settings = settings_for(tmp_path, max_uncompressed_bytes=5)
    data = make_zip({"main.ly": "longer than five bytes\n"})
    with pytest.raises(BundleError, match="uncompressed"):
        extract_bundle(data, "main.ly", tmp_path / "out", settings)


def test_lilypond_environment_hides_server_secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    from komponist.core.compile import lilypond_env

    monkeypatch.setenv("KOMPONIST_SERVER_TOKEN", "secret")
    monkeypatch.setenv("KOMPONIST_SERVER_DATA", "/secret/path")
    monkeypatch.setenv("ORDINARY_VARIABLE", "kept")
    env = lilypond_env()
    assert env["ORDINARY_VARIABLE"] == "kept"
    assert not any(key.startswith("KOMPONIST_SERVER_") for key in env)
