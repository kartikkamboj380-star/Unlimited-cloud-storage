"""Integration tests for upload/download/transfer behaviour."""
from __future__ import annotations

import hashlib

import pytest

from .conftest import make_client, register

pytestmark = pytest.mark.asyncio


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


async def test_upload_download_roundtrip_multiparts(app_factory):
    async with make_client(app_factory(PART_SIZE_MB="1")) as c:
        await register(c)
        payload = b"A" * (3 * 1024 * 1024 + 12345)  # spans 4 parts at 1 MiB
        r = await c.post(
            f"/api/files/upload?name=data.bin&size={len(payload)}&sha256={_sha(payload)}",
            content=payload,
        )
        assert r.status_code == 201, r.text
        body = r.json()
        assert body["parts"] == 4
        assert body["status"] == "ready"
        file_id = body["id"]

        r = await c.get(f"/api/files/{file_id}/download")
        assert r.status_code == 200
        assert len(r.content) == len(payload)
        assert hashlib.sha256(r.content).hexdigest() == _sha(payload)
        assert r.headers["accept-ranges"] == "bytes"


async def test_empty_file(auth_client):
    r = await auth_client.post("/api/files/upload?name=empty.txt&size=0", content=b"")
    assert r.status_code == 201
    fid = r.json()["id"]
    r = await auth_client.get(f"/api/files/{fid}/download")
    assert r.status_code == 200
    assert r.content == b""


async def test_size_mismatch_rejected(auth_client):
    r = await auth_client.post("/api/files/upload?name=x.bin&size=10", content=b"hello")
    assert r.status_code == 400


async def test_checksum_mismatch_rejected_and_cleaned(auth_client):
    payload = b"payload-bytes"
    r = await auth_client.post(
        f"/api/files/upload?name=x.bin&size={len(payload)}&sha256={'0' * 64}", content=payload
    )
    assert r.status_code == 400
    r = await auth_client.get("/api/files")
    assert r.json()["total"] == 0  # no orphan file left behind


async def test_range_requests(app_factory):
    async with make_client(app_factory(PART_SIZE_MB="1")) as c:
        await register(c)
        payload = bytes(range(256)) * 8192  # 2 MiB
        r = await c.post(f"/api/files/upload?name=r.bin&size={len(payload)}", content=payload)
        fid = r.json()["id"]
        full = (await c.get(f"/api/files/{fid}/download")).content

        r = await c.get(f"/api/files/{fid}/download", headers={"Range": "bytes=100-199"})
        assert r.status_code == 206
        assert r.headers["content-range"] == f"bytes 100-199/{len(payload)}"
        assert r.content == full[100:200]

        r = await c.get(f"/api/files/{fid}/download", headers={"Range": "bytes=100-"})
        assert r.status_code == 206
        assert r.content == full[100:]

        r = await c.get(f"/api/files/{fid}/download", headers={"Range": "bytes=-500"})
        assert r.status_code == 206
        assert r.content == full[-500:]

        r = await c.get(f"/api/files/{fid}/download", headers={"Range": "bytes=999999999-"})
        assert r.status_code == 416


async def test_dedupe_flow(auth_client):
    payload = b"duplicate-content" * 1000
    r = await auth_client.post(f"/api/files/upload?name=one.bin&size={len(payload)}", content=payload)
    fid = r.json()["id"]
    r = await auth_client.post("/api/files/dedupe", json={"sha256": _sha(payload), "size": len(payload)})
    assert r.json()["duplicate"] is True
    assert r.json()["file_id"] == fid
    r = await auth_client.post("/api/files/dedupe", json={"sha256": _sha(payload), "size": 1})
    assert r.json()["duplicate"] is False


async def test_verify_integrity(auth_client):
    payload = b"verify-me" * 4096
    r = await auth_client.post(
        f"/api/files/upload?name=v.bin&size={len(payload)}&sha256={_sha(payload)}", content=payload
    )
    fid = r.json()["id"]
    r = await auth_client.post(f"/api/files/{fid}/verify")
    assert r.status_code == 200
    assert r.json()["ok"] is True
    assert r.json()["computed_sha256"] == _sha(payload)


async def test_cross_user_isolation(app_factory):
    async with make_client(app_factory()) as c:
        await register(c, "alice@example.com")
        payload = b"alice secret data"
        r = await c.post(f"/api/files/upload?name=secret.txt&size={len(payload)}", content=payload)
        fid = r.json()["id"]
        r2 = await c.post("/api/auth/register", json={"email": "bob@example.com", "password": "strongpass1"})
        bob_token = r2.json()["token"]
        c.headers["Authorization"] = f"Bearer {bob_token}"
        r = await c.get("/api/files")
        assert r.json()["total"] == 0
        r = await c.get(f"/api/files/{fid}")
        assert r.status_code == 404
        r = await c.get(f"/api/files/{fid}/download")
        assert r.status_code == 404
        r = await c.patch(f"/api/files/{fid}", json={"name": "hax"})
        assert r.status_code == 404
        r = await c.delete(f"/api/files/{fid}")
        assert r.status_code == 404


async def test_max_upload_size_enforced(app_factory):
    async with make_client(app_factory(MAX_FILE_SIZE_GB="0.000001")) as c:
        await register(c)
        payload = b"x" * 10000
        r = await c.post(f"/api/files/upload?name=big.bin&size={len(payload)}", content=payload)
        assert r.status_code == 413


async def test_per_user_upload_cap(app_factory):
    async with make_client(app_factory()) as c:
        await register(c, "adm@example.com")
        r = await c.post("/api/auth/register", json={"email": "victim@example.com", "password": "strongpass1"})
        victim_token = r.json()["token"]
        users = (await c.get("/api/admin/users")).json()
        victim_id = next(u["id"] for u in users if u["email"] == "victim@example.com")
        await c.patch(f"/api/admin/users/{victim_id}", json={"max_upload_gb": 0.000001})
        c.headers["Authorization"] = f"Bearer {victim_token}"
        payload = b"x" * 10000
        r = await c.post(f"/api/files/upload?name=big.bin&size={len(payload)}", content=payload)
        assert r.status_code == 413


async def test_trash_restore_delete(auth_client):
    payload = b"trash me"
    r = await auth_client.post(f"/api/files/upload?name=t.txt&size={len(payload)}", content=payload)
    fid = r.json()["id"]
    r = await auth_client.post(f"/api/files/{fid}/trash")
    assert r.status_code == 200
    r = await auth_client.get("/api/files")
    assert r.json()["total"] == 0
    r = await auth_client.get("/api/files", params={"trashed": "true"})
    assert r.json()["total"] == 1
    r = await auth_client.post(f"/api/files/{fid}/restore")
    assert r.status_code == 200
    r = await auth_client.delete(f"/api/files/{fid}")
    assert r.status_code == 204
    r = await auth_client.get("/api/files", params={"trashed": "true"})
    assert r.json()["total"] == 0
    r = await auth_client.get("/api/auth/me/usage")
    assert r.json()["used_bytes"] == 0


async def test_batch_operations(auth_client):
    ids = []
    for i in range(3):
        r = await auth_client.post(f"/api/files/upload?name=f{i}.txt&size=5", content=f"data{i}".encode())
        ids.append(r.json()["id"])
    r = await auth_client.post("/api/files/batch-trash", json={"ids": ids})
    assert r.status_code == 204
    r = await auth_client.post("/api/files/batch-restore", json={"ids": ids})
    assert r.status_code == 204
    r = await auth_client.post("/api/files/batch-delete", json={"ids": ids})
    assert r.status_code == 204
    r = await auth_client.get("/api/files")
    assert r.json()["total"] == 0


async def test_batch_missing_id_rejected(auth_client):
    r = await auth_client.post("/api/files/upload?name=f.txt&size=5", content=b"data1")
    fid = r.json()["id"]
    r = await auth_client.post("/api/files/batch-trash", json={"ids": [fid, "nonexistent"]})
    assert r.status_code == 404


async def test_rename_and_filters(auth_client):
    r = await auth_client.post("/api/files/upload?name=pic.jpg&size=5&mime=image/jpeg", content=b"JPGxx")
    fid = r.json()["id"]
    r = await auth_client.patch(f"/api/files/{fid}", json={"name": "renamed.jpg", "starred": True})
    assert r.json()["name"] == "renamed.jpg"
    assert r.json()["starred"] is True
    r = await auth_client.get("/api/files", params={"search": "renamed"})
    assert r.json()["total"] == 1
    r = await auth_client.get("/api/files", params={"type": "image"})
    assert r.json()["total"] == 1
    r = await auth_client.get("/api/files", params={"type": "video"})
    assert r.json()["total"] == 0
    r = await auth_client.get("/api/files", params={"starred": "true"})
    assert r.json()["total"] == 1


async def test_filename_sanitized(auth_client):
    r = await auth_client.post("/api/files/upload?name=..%2F..%2Fetc%2Fpasswd&size=5", content=b"data1")
    name = r.json()["name"]
    assert "/" not in name and "\\" not in name and ".." not in name


async def test_thumbnail_for_images(app_factory):
    try:
        import io

        from PIL import Image

        buf = io.BytesIO()
        Image.new("RGB", (100, 100), color=(200, 30, 30)).save(buf, "PNG")
        png = buf.getvalue()
    except ImportError:  # Pillow optional
        pytest.skip("Pillow not installed")

    async with make_client(app_factory()) as c:
        await register(c)
        r = await c.post(
            f"/api/files/upload?name=img.png&size={len(png)}&mime=image/png", content=png
        )
        fid = r.json()["id"]
        assert r.json()["thumb"] is True
        r = await c.get(f"/api/files/{fid}/thumbnail")
        assert r.status_code == 200
        assert r.headers["content-type"] == "image/jpeg"
