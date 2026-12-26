"""Admin routes: user management, global stats, channel disaster-recovery rebuild."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request, status
from sqlalchemy import func, select

from ..deps import AdminDep, Db, FilesDep, SettingsDep, StorageDep, require_storage_ready
from ..models import File, FilePart, User, utcnow
from ..schemas import AdminUserPatch, RebuildOut, UserOut
from ..utils import audit, guess_mime, sanitize_name

router = APIRouter(prefix="/admin", tags=["admin"])


@router.get("/users", response_model=list[UserOut])
async def list_users(request: Request, admin: AdminDep) -> list[UserOut]:
    async with Db(request) as db:
        rows = (await db.execute(select(User).order_by(User.created_at))).scalars().all()
        return [
            UserOut(
                id=u.id, email=u.email, name=u.name, is_admin=u.is_admin, disabled=u.disabled,
                used_bytes=u.used_bytes, max_upload_bytes=u.max_upload_bytes, created_at=u.created_at,
            )
            for u in rows
        ]


@router.patch("/users/{user_id}", response_model=UserOut)
async def patch_user(request: Request, user_id: str, payload: AdminUserPatch, admin: AdminDep) -> UserOut:
    async with Db(request) as db:
        user = await db.get(User, user_id)
        if user is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "User not found")
        if user.id == admin.id:
            if payload.disabled or payload.is_admin is False:
                raise HTTPException(status.HTTP_400_BAD_REQUEST, "You cannot disable or demote yourself")
        if payload.disabled is not None:
            user.disabled = payload.disabled
        if payload.is_admin is not None:
            user.is_admin = payload.is_admin
        if payload.max_upload_gb is not None:
            user.max_upload_bytes = (
                int(payload.max_upload_gb * (1 << 30)) if payload.max_upload_gb > 0 else None
            )
        await audit(db, admin.id, "admin_patch_user", user.email, request.client.host if request.client else "")
        await db.commit()
        return UserOut(
            id=user.id, email=user.email, name=user.name, is_admin=user.is_admin, disabled=user.disabled,
            used_bytes=user.used_bytes, max_upload_bytes=user.max_upload_bytes, created_at=user.created_at,
        )


@router.get("/stats")
async def stats(request: Request, admin: AdminDep, settings: SettingsDep):
    async with Db(request) as db:
        users = int((await db.execute(select(func.count()).select_from(User))).scalar_one())
        files = int(
            (await db.execute(select(func.count()).select_from(File).where(File.status == "ready"))).scalar_one()
        )
        stored = int(
            (
                await db.execute(
                    select(func.coalesce(func.sum(File.size), 0)).where(File.status.in_(("ready", "trashed")))
                )
            ).scalar_one()
        )
        shares = int((await db.execute(select(func.count()).select_from(File))).scalar_one())
    return {
        "users": users,
        "files": files,
        "stored_bytes": stored,
        "shares": shares,
        "storage_mode": settings.telegram_mock and "mock" or "telegram",
    }


@router.get("/traffic")
async def traffic(request: Request, admin: AdminDep):
    """How many bytes the server really moved (and per route).

    This is the number that decides the running cost: a relayed download
    shows up here with the full size of the file, a direct download only
    with a few hundred bytes of catalogue.
    """
    meter = getattr(request.app.state, "traffic", None)
    if meter is None:
        return {"requests": 0, "sent_bytes": 0, "received_bytes": 0, "routes": {}}
    return meter.snapshot()


@router.post("/traffic/reset")
async def traffic_reset(request: Request, admin: AdminDep):
    """Start the measurement over (used by the benchmarks)."""
    meter = getattr(request.app.state, "traffic", None)
    if meter is not None:
        meter.reset()
    return {"ok": True}


@router.post("/rebuild", response_model=RebuildOut)
async def rebuild(request: Request, admin: AdminDep, files: FilesDep, storage: StorageDep, settings: SettingsDep):
    """Disaster recovery: scan the storage channel and rebuild missing DB rows from captions."""
    await require_storage_ready(storage)
    scanned = 0
    skipped = 0
    created = 0
    groups: dict[str, dict] = {}
    async for ref, psize, meta in storage.iter_captions():
        scanned += 1
        fid = str(meta.get("f") or "")
        if not fid:
            continue
        groups.setdefault(fid, {"owner": meta.get("o"), "name": meta.get("nm"), "mime": meta.get("m"), "parts": []})
        groups[fid]["parts"].append({"idx": int(meta.get("i", 0)), "ref": ref, "size": psize})

    async with Db(request) as db:
        for fid, info in groups.items():
            existing_file = await db.get(File, fid)
            owner_id = info["owner"]
            owner = await db.get(User, owner_id) if owner_id else None
            if existing_file is None:
                if owner is None:
                    skipped += 1
                    continue
                parts_sorted = sorted(info["parts"], key=lambda p: p["idx"])
                total = sum(p["size"] for p in parts_sorted)
                name = sanitize_name(info["name"] or "restored-file", 255)
                mime = guess_mime(name, info["mime"])
                row = File(
                    id=fid[:32],
                    owner_id=owner.id,
                    name=name,
                    mime=mime,
                    size=total,
                    status="ready",
                    parts=len(parts_sorted),
                    sha256=None,  # recovered parts lack the original checksum
                    created_at=utcnow(),
                    updated_at=utcnow(),
                )
                db.add(row)
                for p in parts_sorted:
                    db.add(FilePart(file_id=row.id, idx=p["idx"], ref=p["ref"], size=p["size"]))
                owner.used_bytes += total
                created += 1
            else:
                known_refs = {
                    r.ref
                    for r in (
                        await db.execute(select(FilePart).where(FilePart.file_id == fid))
                    ).scalars().all()
                }
                for p in info["parts"]:
                    if p["ref"] not in known_refs:
                        db.add(FilePart(file_id=fid, idx=p["idx"], ref=p["ref"], size=p["size"]))
                if existing_file.status == "uploading" and existing_file.size == sum(
                    p["size"] for p in info["parts"]
                ):
                    existing_file.status = "ready"
                    existing_file.parts = len(info["parts"])
        await files.recompute_used_bytes(db)
        await audit(db, admin.id, "admin_rebuild", f"scanned={scanned} created={created}")
        await db.commit()
    return RebuildOut(scanned_parts=scanned, created_files=created, skipped_existing=skipped)
