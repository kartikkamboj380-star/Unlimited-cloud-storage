"""Tests for download tickets, GET share downloads and misc transfer endpoints."""
from __future__ import annotations

import hashlib

import pytest

pytestmark = pytest.mark.asyncio


async def _upload(auth_client, payload: bytes, name="t.bin"):
    r = await auth_client.post(f"/api/files/upload?name={name}&size={len(payload)}", content=payload)
    assert r.status_code == 201, r.text
    return r.json()["id"]


async def test_download_ticket_flow(auth_client):
    payload = b"ticketed download" * 50
    fid = await _upload(auth_client, payload)
    r = await auth_client.post(f"/api/files/{fid}/download-ticket")
    assert r.status_code == 200
    ticket = r.json()["ticket"]
    assert ticket
    # client drops the Authorization header: ticket alone must work
    auth_client.headers.pop("Authorization")
    r = await auth_client.get(f"/api/files/{fid}/download", params={"ticket": ticket})
    assert r.status_code == 200
    assert r.content == payload
    # tickets are single-use
    r = await auth_client.get(f"/api/files/{fid}/download", params={"ticket": ticket})
    assert r.status_code == 403


async def test_download_requires_auth(auth_client):
    fid = await _upload(auth_client, b"data")
    auth_client.headers.pop("Authorization")
    r = await auth_client.get(f"/api/files/{fid}/download")
    assert r.status_code == 401


async def test_get_share_download(auth_client):
    payload = b"public get download" * 10
    fid = await _upload(auth_client, payload)
    r = await auth_client.post("/api/shares", json={"file_id": fid})
    token = r.json()["token"]
    auth_client.headers.pop("Authorization")
    r = await auth_client.get(f"/api/public/shares/{token}/download")
    assert r.status_code == 200
    assert r.content == payload
    r = await auth_client.get(f"/api/public/shares/{token}/download", headers={"Range": "bytes=0-4"})
    assert r.status_code == 206
    assert r.content == payload[:5]


async def test_get_share_with_password_query(auth_client):
    payload = b"pw protected"
    fid = await _upload(auth_client, payload)
    r = await auth_client.post("/api/shares", json={"file_id": fid, "password": "abc12345"})
    token = r.json()["token"]
    auth_client.headers.pop("Authorization")
    r = await auth_client.get(f"/api/public/shares/{token}/download")
    assert r.status_code == 403
    r = await auth_client.get(f"/api/public/shares/{token}/download", params={"password": "abc12345"})
    assert r.status_code == 200
    assert r.content == payload


async def test_checksum_header_roundtrip(auth_client):
    payload = b"integrity" * 2048
    digest = hashlib.sha256(payload).hexdigest()
    fid = await _upload(auth_client, payload, name="integrity.txt")
    r = await auth_client.post(f"/api/files/{fid}/verify")
    body = r.json()
    assert body["ok"] is True
    assert body["computed_sha256"] == digest
