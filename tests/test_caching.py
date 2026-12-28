from pathlib import Path

from fastapi.staticfiles import StaticFiles

from tests.test_api import AUTH, client, folder  # noqa: F401


def test_only_built_files_are_kept_by_browsers(folder, monkeypatch):  # noqa: F811
    site = folder.parents[1] / "site"
    built = site / "web/dist/assets"
    built.mkdir(parents=True)
    (built / "index-abc123.js").write_text("synthetic")
    (built.parent / "index.html").write_text("<p>synthetic</p>")
    is_dir = Path.is_dir
    monkeypatch.setattr(
        "server.main.StaticFiles",
        lambda directory, html: StaticFiles(directory=site / directory, html=html),
    )
    monkeypatch.setattr(Path, "is_dir", lambda p: p == Path("web/dist") or is_dir(p))
    with client() as c:
        file = c.get("/assets/index-abc123.js")
        assert file.text == "synthetic"
        assert file.headers["cache-control"] == "public, max-age=31536000, immutable"
        same = c.get(
            "/assets/index-abc123.js", headers={"If-None-Match": file.headers["etag"]}
        )
        assert same.status_code == 304 and "immutable" in same.headers["cache-control"]
        c.post("/api/v1/auth/setup", json=AUTH)
        for url in ("/", "/assets/gone.js", "/api/v1/session", "/api/v1/library"):
            assert c.get(url).headers["cache-control"] == "no-store", url
