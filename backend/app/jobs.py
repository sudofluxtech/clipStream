"""Background jobs. Each one is idempotent, because a queue may deliver the same message twice."""
import tempfile
from pathlib import Path

from . import ai, media
from .config import Settings
from .observability import log
from .storage import thumbnail_name


class Jobs:
    def __init__(self, settings: Settings, store, storage):
        self.settings, self.store, self.storage = settings, store, storage

    async def run(self, job: dict) -> None:
        handlers = {"video": self.process_video, "comment": self.process_comment, "delete": self.delete_video}
        await handlers[job["kind"]](job)

    async def process_video(self, job: dict) -> None:
        video_id = job["video_id"]
        video = await self.store.get_video(video_id)
        if video is None or video["status"] != "processing":
            log("video job skipped", video_id=video_id, reason="deleted" if video is None else "already done")
            return
        try:
            with tempfile.TemporaryDirectory() as folder:
                path = Path(folder) / "input"
                if not await self.storage.download_to(video["blob_name"], path):
                    raise media.InvalidMedia("The uploaded file is missing.")
                duration = await media.probe_duration(path)
                if duration and duration > self.settings.max_video_seconds:
                    raise media.InvalidMedia(f"Videos must be {self.settings.max_video_seconds} seconds or shorter.")
                thumbnail = await media.make_thumbnail(path, duration)
        except media.InvalidMedia as exc:  # permanent: retrying the same bytes cannot succeed
            await self.store.patch_video(video_id, {"status": "failed", "processing_error": str(exc)})
            log("video rejected", video_id=video_id, reason=str(exc))
            return
        name = thumbnail_name(video["author_id"], video_id)  # fixed name: a retry overwrites, never duplicates
        await self.storage.upload_bytes(name, thumbnail, "image/jpeg")
        analysis = await ai.analyze_image(self.settings, thumbnail) or {"tags": [], "caption": "", "flagged": False}
        updated = await self.store.patch_video(
            video_id,
            {
                "status": "ready",
                "visible": not analysis["flagged"],
                "is_flagged": analysis["flagged"],
                "thumbnail_blob_name": name,
                "duration_seconds": duration,
                "tags": analysis["tags"],
                "ai_caption": analysis["caption"],
            },
        )
        if updated is None:  # deleted by its owner while we were working
            await self.storage.delete(name)

    async def process_comment(self, job: dict) -> None:
        comment = await self.store.get_comment(job["comment_id"])
        if comment is None or comment["sentiment"] != "pending":
            return
        label, score = await ai.analyze_sentiment(self.settings, comment["text"])
        await self.store.patch_item(
            comment["videoId"], comment["id"], {"sentiment": label, "sentiment_score": score}
        )

    async def delete_video(self, job: dict) -> None:
        await self.store.delete_partition(job["video_id"])
        for blob in job["blobs"]:
            await self.storage.delete(blob)

    async def give_up(self, job: dict) -> None:
        """All attempts are used: show the user a clear state instead of "processing" for ever."""
        if job.get("kind") == "video":
            error = "Processing failed. Please upload the video again."
            await self.store.patch_video(job["video_id"], {"status": "failed", "processing_error": error})
        elif job.get("kind") == "comment":
            await self.store.patch_item(job["video_id"], job["comment_id"], {"sentiment": "unknown"})
