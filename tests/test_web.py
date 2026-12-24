from pathlib import Path

from fastapi.testclient import TestClient

from tgdrive.config import AppConfig, ConfigStore
from tgdrive.controller import DriveController
from tgdrive.web.app import create_app

def test_web_ui_crud_upload_download_and_settings(tmp_path: Path):
    store = ConfigStore(data_dir=tmp_path / "data")
    store.save(
        AppConfig(
            api_id=12345678,
            api_hash="abcd1234secret9999",
            channel_id=99887766,
            channel_title="TG Drive",
            drive_letter="T:",
        )
    )
    ctrl = DriveController(store)
    app = create_app(ctrl)
    client = TestClient(app)

    try:
        r_home = client.get("/")
        assert r_home.status_code == 200
        assert "TG Drive" in r_home.text

        r_status = client.get("/api/status")
        assert r_status.status_code == 200
        s = r_status.json()
        assert s["channel_id"] == 99887766
        assert "secret" not in str(s)
        assert s["api_hash_masked"].endswith("9999")

        r_mkdir = client.post("/api/mkdir", json={"parent": "/", "name": "Photos"})
        assert r_mkdir.status_code == 200
        assert r_mkdir.json()["entry"]["path"] == "/Photos"

        r_up = client.post(
            "/api/upload",
            data={"path": "/Photos"},
            files={"files": ("hello.txt", b"hello web ui!", "text/plain")},
        )
        assert r_up.status_code == 200
        uploaded = r_up.json()["uploaded"]
        assert len(uploaded) == 1
        assert uploaded[0]["path"] == "/Photos/hello.txt"
        assert uploaded[0]["size"] == 13
        assert uploaded[0]["uid"].startswith("TG-")
        assert len(uploaded[0]["sha256"]) == 64

        r_list = client.get("/api/files", params={"path": "/Photos"})
        assert r_list.status_code == 200
        assert [e["name"] for e in r_list.json()["entries"]] == ["hello.txt"]

        for query in ("hello", uploaded[0]["uid"], uploaded[0]["sha256"][:10]):
            r_search = client.get("/api/files", params={"path": "/", "q": query})
            assert r_search.status_code == 200
            assert len(r_search.json()["entries"]) == 1

        r_dl = client.get("/api/download", params={"path": "/Photos/hello.txt", "inline": 1})
        assert r_dl.status_code == 200
        assert r_dl.content == b"hello web ui!"

        r_ren = client.post(
            "/api/rename",
            json={"old_path": "/Photos/hello.txt", "new_path": "/Photos/greeting.txt"},
        )
        assert r_ren.status_code == 200
        assert r_ren.json()["entry"]["path"] == "/Photos/greeting.txt"

        import json as _json
        r_uf = client.post(
            "/api/upload-folder",
            data={
                "path": "/",
                "folder_name": "BundleDir",
                "relative_paths": _json.dumps(["a.txt", "nested/b.txt"]),
            },
            files=[
                ("files", ("a.txt", b"alpha", "text/plain")),
                ("files", ("b.txt", b"beta", "text/plain")),
            ],
        )
        assert r_uf.status_code == 200
        assert len(r_uf.json()["uploaded"]) == 2
        assert client.get("/api/files", params={"path": "/BundleDir/nested"}).json()["entries"][0]["name"] == "b.txt"

        r_set = client.post(
            "/api/settings",
            json={
                "drive_letter": "Z:",
                "channel_title": "My Cloud",
                "cache_max_mb": 4096,
                "upload_workers": 6,
                "chunk_concurrency": 6,
                "zip_files": False,
            },
        )
        assert r_set.status_code == 200
        assert r_set.json()["drive_letter"] == "Z:"
        assert r_set.json()["cache_max_mb"] == 4096
        assert r_set.json()["upload_workers"] == 6
        assert r_set.json()["chunk_concurrency"] == 6
        assert r_set.json()["zip_files"] is False
        assert "openssl" in r_set.json()["crypto_backend"] or r_set.json()["crypto_backend"] == "cryptg"

        r_logs = client.get("/api/logs")
        assert r_logs.status_code == 200
        assert len(r_logs.json()["logs"]) > 0

        r_del = client.post("/api/delete", json={"path": "/Photos", "recursive": True})
        assert r_del.status_code == 200
        assert r_del.json()["deleted"] == 2
        r_del2 = client.post("/api/delete", json={"path": "/BundleDir", "recursive": True})
        assert r_del2.status_code == 200
        assert r_del2.json()["deleted"] == 4
        assert client.get("/api/files", params={"path": "/"}).json()["entries"] == []
    finally:
        ctrl.shutdown()
