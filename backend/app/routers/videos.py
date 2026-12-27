"""Uploads, feed, video detail, likes and comments."""
import asyncio
import logging
import re
import uuid
from typing import Annotated
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Query, Request, Response

from ..config import ALLOWED_VIDEO_TYPES
from ..errors import ApiError, field_error, forbidden, not_found
from ..observability import log
from ..schemas import CommentIn, CommentOut, CommentPage, LikeOut, UploadIn, VideoIn, VideoOut, VideoPage, VideoPatch
from ..security import RateLimit, Viewer, current_viewer, optional_viewer
from ..storage import thumbnail_name
from ..store import AlreadyExists

router = APIRouter(prefix="/api", tags=["videos"])
upload_limit = RateLimit(calls=60, seconds=3600)
Cursor = Annotated[str | None, Query(pattern=r"^[\w:.-]{20,60}$")]
VIDEO_ID = re.compile(r"[0-9a-f]{32}")
COMMENT_ID = re.compile(r"[0-9a-f]{32}-[0-9a-f]{32}")


def author_fields(viewer: Viewer) -> dict:
    """The author's name is copied into each item, so a feed page needs no lookups in the users container."""
    return {"author_id": viewer.uid, "author": viewer.username, "author_key": viewer.username.lower()}


async def enqueue(request: Request, kind: str, **job) -> None:
    """The record is already saved, so a queue outage must not fail the request. The reconciler resends it."""
    try:
        await request.app.state.queue.send(kind, **job)
    except Exception as exc:
        log("job not queued", logging.ERROR, kind=kind, error=type(exc).__name__, **job)


async def load_video(request: Request, video_id: str, viewer: Viewer | None) -> dict:
    video = await request.app.state.store.get_video(video_id) if VIDEO_ID.fullmatch(video_id) else None
    # Unfinished and flagged videos look non-existent to everyone except their author.
    if video is None or not (video["visible"] or (viewer and viewer.uid == video["author_id"])):
        raise not_found()
    return video


async def present(request: Request, videos: list[dict], viewer: Viewer | None) -> list[dict]:
    state = request.app.state
    liked = await state.store.liked_video_ids(viewer.uid, [v["id"] for v in videos]) if viewer else set()

    async def one(video: dict) -> dict:
        thumbnail = video["thumbnail_blob_name"]
        return {
            **video,
            "video_url": await state.storage.read_url(video["blob_name"]),
            "thumbnail_url": await state.storage.read_url(thumbnail) if thumbnail else None,
            "liked_by_me": video["id"] in liked,
            "is_owner": bool(viewer and viewer.uid == video["author_id"]),
        }

    return await asyncio.gather(*(one(video) for video in videos))


def next_link(path: str, items: list[dict], limit: int, **query) -> str | None:
    """One extra item is always requested; its presence means there is another page."""
    if len(items) <= limit:
        return None
    parameters = {k: v for k, v in query.items() if v} | {"cursor": items[limit - 1]["sort_key"]}
    return f"{path}?{urlencode(parameters)}"


@router.post("/videos/upload-url/", dependencies=[Depends(upload_limit)])
async def request_upload(body: UploadIn, request: Request, viewer: Viewer = Depends(current_viewer)):
    """Step 1: get permission to upload one file straight to Blob Storage."""
    state = request.app.state
    if body.size_bytes > state.settings.max_video_bytes:
        raise field_error("size_bytes", f"The video must be {state.settings.max_video_bytes // 1048576} MB or smaller.")
    name = f"videos/{viewer.uid}/{uuid.uuid4().hex}.{ALLOWED_VIDEO_TYPES[body.content_type]}"
    return {
        "video": {"blob_name": name, "upload_url": await state.storage.upload_url(name)},
        "expires_in_minutes": state.settings.sas_upload_minutes,
        "max_bytes": state.settings.max_video_bytes,
    }


@router.post("/videos/", status_code=202, response_model=VideoOut)
async def create_video(body: VideoIn, request: Request, viewer: Viewer = Depends(current_viewer)):
    """Step 2: register the uploaded file. 202 Accepted: the worker finishes the job in the background."""
    state = request.app.state
    # Users may only register files inside their own folder, under a name the server generated.
    extensions = "|".join(ALLOWED_VIDEO_TYPES.values())
    match = re.fullmatch(rf"videos/{viewer.uid}/([0-9a-f]{{32}})\.({extensions})", body.blob_name)
    if not match:
        raise field_error("blob_name", "Invalid video reference.")
    # Never trust the client: check what was really uploaded.
    properties = await state.storage.get_properties(body.blob_name)
    if properties is None:
        raise field_error("blob_name", "Video file not found in storage. Upload it first.")
    if properties["size"] > state.settings.max_video_bytes or properties["content_type"] not in ALLOWED_VIDEO_TYPES:
        await state.storage.delete(body.blob_name)
        raise field_error("blob_name", "Uploaded file is too large or not an allowed video type.")
    fields = {
        "title": body.title,
        "description": body.description,
        "blob_name": body.blob_name,
        "content_type": properties["content_type"],
        "size_bytes": properties["size"],
        "duration_seconds": None,
    }
    try:
        video = await state.store.create_video(match[1], author_fields(viewer), fields)
    except AlreadyExists as exc:
        raise field_error("blob_name", "This upload has already been registered.") from exc
    await enqueue(request, "video", video_id=video["id"])
    return (await present(request, [video], viewer))[0]


@router.get("/videos/", response_model=VideoPage)
async def feed(
    request: Request,
    author: Annotated[str | None, Query(max_length=30)] = None,
    cursor: Cursor = None,
    page_size: Annotated[int, Query(ge=1, le=50)] = 10,
    viewer: Viewer | None = Depends(optional_viewer),
):
    videos = await request.app.state.store.feed(viewer and viewer.uid, author, cursor, page_size + 1)
    custom_size = page_size if page_size != 10 else None
    return {
        "next": next_link("/videos/", videos, page_size, author=author, page_size=custom_size),
        "results": await present(request, videos[:page_size], viewer),
    }


@router.get("/videos/{video_id}/", response_model=VideoOut)
async def detail(video_id: str, request: Request, viewer: Viewer | None = Depends(optional_viewer)):
    return (await present(request, [await load_video(request, video_id, viewer)], viewer))[0]


@router.patch("/videos/{video_id}/", response_model=VideoOut)
async def edit(video_id: str, body: VideoPatch, request: Request, viewer: Viewer = Depends(current_viewer)):
    video = await load_video(request, video_id, viewer)
    if video["author_id"] != viewer.uid:
        raise forbidden()
    if changes := body.model_dump(exclude_none=True):
        video = await request.app.state.store.patch_video(video_id, changes)
        if video is None:
            raise not_found()
    return (await present(request, [video], viewer))[0]


@router.delete("/videos/{video_id}/", status_code=204)
async def delete(video_id: str, request: Request, viewer: Viewer = Depends(current_viewer)):
    """The video disappears at once; the worker removes its files, likes and comments."""
    state = request.app.state
    video = await load_video(request, video_id, viewer)
    if video["author_id"] != viewer.uid:
        raise forbidden()
    # Queue the clean-up first: if that fails nothing has been deleted, and the user can simply try again.
    blobs = [video["blob_name"], thumbnail_name(video["author_id"], video_id)]
    try:
        await state.queue.send("delete", video_id=video_id, blobs=blobs)
    except Exception as exc:
        log("delete not queued", logging.ERROR, video_id=video_id, error=type(exc).__name__)
        raise ApiError(503, {"detail": "The video could not be deleted right now. Try again."}) from exc
    await state.store.delete_video(video_id)
    return Response(status_code=204)


@router.api_route("/videos/{video_id}/like/", methods=["POST", "DELETE"], response_model=LikeOut)
async def like(video_id: str, request: Request, viewer: Viewer = Depends(current_viewer)):
    await load_video(request, video_id, viewer)
    liked = request.method == "POST"
    count = await request.app.state.store.set_like(video_id, viewer.uid, liked)
    if count is None:
        raise not_found()
    return {"liked": liked, "like_count": count}


def comment_out(comment: dict, video: dict, viewer: Viewer | None) -> dict:
    return {**comment, "can_delete": bool(viewer and viewer.uid in (comment["author_id"], video["author_id"]))}


@router.get("/videos/{video_id}/comments/", response_model=CommentPage)
async def list_comments(
    video_id: str, request: Request, cursor: Cursor = None, viewer: Viewer | None = Depends(optional_viewer)
):
    video = await load_video(request, video_id, viewer)
    comments = await request.app.state.store.comments(video_id, cursor, 21)
    return {
        "next": next_link(f"/videos/{video_id}/comments/", comments, 20),
        "results": [comment_out(comment, video, viewer) for comment in comments[:20]],
    }


@router.post("/videos/{video_id}/comments/", status_code=201, response_model=CommentOut)
async def add_comment(video_id: str, body: CommentIn, request: Request, viewer: Viewer = Depends(current_viewer)):
    video = await load_video(request, video_id, viewer)
    comment = await request.app.state.store.add_comment(video_id, author_fields(viewer), body.text)
    if comment is None:
        raise not_found()
    await enqueue(request, "comment", video_id=video_id, comment_id=comment["id"])
    return comment_out(comment, video, viewer)


@router.delete("/comments/{comment_id}/", status_code=204)
async def delete_comment(comment_id: str, request: Request, viewer: Viewer = Depends(current_viewer)):
    store = request.app.state.store
    comment = await store.get_comment(comment_id) if COMMENT_ID.fullmatch(comment_id) else None
    video = comment and await store.get_video(comment["videoId"])
    if not video:
        raise not_found()
    if viewer.uid not in (comment["author_id"], video["author_id"]):
        raise forbidden()
    await store.delete_comment(comment)
    return Response(status_code=204)
