"""Tests for the POST tunnel that carries a PATCH a client cannot send.

The `HttpURLConnection` of Java knows a fixed list of methods and answers with
"Invalid HTTP method: PATCH" for anything outside it, so the native Android
app sends such a request as POST and names the method it meant in
`X-HTTP-Method-Override`. These tests hold the server end of that bargain: the
override has to work, and it must not be able to turn a POST into something the
server would not have routed on its own.
"""
from __future__ import annotations

import pytest

from .conftest import make_client, register

pytestmark = pytest.mark.asyncio


async def _file(auth_client, name="note.txt", body=b"first body"):
    r = await auth_client.post(
        f"/api/files/upload?name={name}&size={len(body)}", content=body
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


async def test_patch_reaches_the_route_it_names(auth_client):
    fid = await _file(auth_client)
    r = await auth_client.post(
        f"/api/files/{fid}",
        json={"name": "renamed-by-the-app.txt"},
        headers={"X-HTTP-Method-Override": "PATCH"},
    )
    assert r.status_code == 200, r.text
    assert r.json()["name"] == "renamed-by-the-app.txt"
    got = await auth_client.get(f"/api/files/{fid}")
    assert got.json()["name"] == "renamed-by-the-app.txt"


async def test_the_override_is_case_insensitive(auth_client):
    fid = await _file(auth_client)
    r = await auth_client.post(
        f"/api/files/{fid}", json={"starred": True},
        headers={"X-HTTP-Method-Override": "patch"},
    )
    assert r.status_code == 200, r.text
    assert r.json()["starred"] is True


async def test_a_plain_post_still_behaves_like_a_post(client):
    """The tunnel may not change what a request without the header does."""
    r = await client.post(
        "/api/auth/register",
        json={"email": "plain@example.com", "password": "strongpass1", "name": "Plain"},
    )
    assert r.status_code == 201, r.text


async def test_a_method_that_the_api_does_not_have_is_not_invented(auth_client):
    """`POST /api/auth/register` has no PUT form - the override must not make one."""
    r = await auth_client.post(
        "/api/auth/register",
        json={"email": "put@example.com", "password": "strongpass1", "name": "Put"},
        headers={"X-HTTP-Method-Override": "PUT"},
    )
    assert r.status_code == 405, r.text


async def test_a_method_outside_the_list_is_ignored(auth_client):
    """Only PATCH, PUT and DELETE are tunnelled; a request cannot become a TRACE."""
    fid = await _file(auth_client)
    r = await auth_client.post(
        f"/api/files/{fid}", json={"name": "nope.txt"},
        headers={"X-HTTP-Method-Override": "TRACE"},
    )
    # it stays a POST on a route that has no POST form
    assert r.status_code == 405, r.text
    got = await auth_client.get(f"/api/files/{fid}")
    assert got.json()["name"] == "note.txt"


async def test_delete_can_be_tunnelled(auth_client):
    fid = await _file(auth_client, name="gone.txt")
    r = await auth_client.post(
        f"/api/files/{fid}", headers={"X-HTTP-Method-Override": "DELETE"}
    )
    assert r.status_code == 204, r.text
    assert (await auth_client.get(f"/api/files/{fid}")).status_code == 404


async def test_ownership_is_still_enforced(app_factory):
    """The override must not open a door: another account cannot patch a file."""
    app = app_factory()
    async with make_client(app) as owner:
        await register(owner, email="own@example.com")
        fid = await _file(owner)
    # the stranger is a second client of the same server, with its own token
    async with make_client(app) as stranger:
        await register(stranger, email="other@example.com")
        r = await stranger.post(
            f"/api/files/{fid}", json={"name": "stolen.txt"},
            headers={"X-HTTP-Method-Override": "PATCH"},
        )
        # a foreign object is answered with 404, not 403 - the rule of the API
        assert r.status_code == 404, r.text
