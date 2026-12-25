"""Folder management routes (folders are virtual containers stored in the DB)."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request, Response, status
from sqlalchemy import delete, select

from ..deps import Db, UserDep
from ..models import File, Folder, utcnow
from ..schemas import FolderIn, FolderOut, FolderPatch
from ..utils import sanitize_name

router = APIRouter(prefix="/folders", tags=["folders"])


def _out(f: Folder) -> FolderOut:
    return FolderOut(id=f.id, name=f.name, parent_id=f.parent_id, created_at=f.created_at)


async def _owned(db, folder_id: str, user_id: str) -> Folder:
    folder = await db.get(Folder, folder_id)
    if folder is None or folder.owner_id != user_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Folder not found")
    return folder


@router.post("", response_model=FolderOut, status_code=201)
async def create_folder(payload: FolderIn, request: Request, user: UserDep) -> FolderOut:
    async with Db(request) as db:
        if payload.parent_id:
            await _owned(db, payload.parent_id, user.id)
        folder = Folder(
            owner_id=user.id,
            name=sanitize_name(payload.name, 255),
            parent_id=payload.parent_id or None,
        )
        db.add(folder)
        await db.commit()
        await db.refresh(folder)
        return _out(folder)


@router.get("", response_model=list[FolderOut])
async def list_folders(request: Request, user: UserDep) -> list[FolderOut]:
    async with Db(request) as db:
        rows = (
            await db.execute(select(Folder).where(Folder.owner_id == user.id).order_by(Folder.name))
        ).scalars().all()
        return [_out(r) for r in rows]


@router.patch("/{folder_id}", response_model=FolderOut)
async def patch_folder(request: Request, folder_id: str, payload: FolderPatch, user: UserDep) -> FolderOut:
    async with Db(request) as db:
        folder = await _owned(db, folder_id, user.id)
        if payload.parent_id is not None:
            new_parent = payload.parent_id or None
            if new_parent:
                await _owned(db, new_parent, user.id)
                # prevent moving a folder into its own subtree
                cursor = new_parent
                depth = 0
                while cursor and depth < 64:
                    if cursor == folder.id:
                        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Cannot move a folder into itself")
                    parent = await db.get(Folder, cursor)
                    cursor = parent.parent_id if parent else None
                    depth += 1
            folder.parent_id = new_parent
        if payload.name is not None:
            folder.name = sanitize_name(payload.name, 255)
        await db.commit()
        return _out(folder)


@router.delete("/{folder_id}", status_code=204)
async def delete_folder(request: Request, folder_id: str, user: UserDep) -> Response:
    """Delete folder (recursively); contained files go to Trash, never straight deletion."""
    async with Db(request) as db:
        folder = await _owned(db, folder_id, user.id)
        # collect subtree
        ids = [folder.id]
        frontier = [folder.id]
        while frontier and len(ids) < 5000:
            children = (
                await db.execute(select(Folder).where(Folder.parent_id.in_(frontier)))
            ).scalars().all()
            frontier = [c.id for c in children if c.id not in ids]
            ids.extend(frontier)
        now = utcnow()
        files = (
            await db.execute(
                select(File).where(File.owner_id == user.id, File.folder_id.in_(ids), File.status == "ready")
            )
        ).scalars().all()
        for f in files:
            f.status = "trashed"
            f.trashed_at = now
            f.folder_id = None
        await db.execute(delete(Folder).where(Folder.id.in_(ids)))
        await db.commit()
    return Response(status_code=204)
