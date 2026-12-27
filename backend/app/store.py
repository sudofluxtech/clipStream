"""Azure Cosmos DB for NoSQL data layer.

Container  Partition key  Items
users      /id            user (id = lower-case username) and email reservation (id = "email:<sha256>")
videos     /videoId       the video, plus its likes and comments

Why likes and comments share the video's partition: a transactional batch only works inside one logical
partition. It lets us add a like and change like_count atomically, and list comments from one partition.
Trade-off: the global feed is a cross-partition query, and one viral video is a potential hot partition.
"""
import asyncio
import hashlib
import re
import uuid
from datetime import UTC, datetime, timedelta

from azure.core import MatchConditions
from azure.cosmos import PartitionKey
from azure.cosmos.aio import CosmosClient
from azure.cosmos.exceptions import (
    CosmosBatchOperationError,
    CosmosHttpResponseError,
    CosmosResourceExistsError,
    CosmosResourceNotFoundError,
)

from .config import Settings
from .observability import record_cosmos_response


USERNAME = re.compile(r"[A-Za-z0-9_.-]{3,30}")


class EmailTaken(Exception):
    pass


class UsernameTaken(Exception):
    pass


class AlreadyExists(Exception):
    pass


def timestamp(moment: datetime | None = None) -> str:
    """Fixed-width UTC text, so alphabetical order is chronological order."""
    return (moment or datetime.now(UTC)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def sort_key(created_at: str, item_id: str) -> str:
    """Unique and time-ordered: the keyset used for pagination, even if two items share a timestamp."""
    return f"{created_at}_{item_id[-8:]}"


def email_id(email: str) -> str:
    return "email:" + hashlib.sha256(email.encode()).hexdigest()


def failed_status(error: CosmosBatchOperationError) -> int:
    """Status of the operation that made a batch fail (the others report 424 Failed Dependency)."""
    for result in error.operation_responses or []:
        code = int(result.get("statusCode", 0))
        if code >= 400 and code != 424:
            return code
    return 0


class Store:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.credential = None
        if settings.cosmos_key:
            credential = settings.cosmos_key
        else:
            from azure.identity.aio import DefaultAzureCredential

            credential = self.credential = DefaultAzureCredential()
        options = {}
        if settings.cosmos_emulator:
            # The emulator advertises 127.0.0.1, which is wrong from inside another container.
            options = {"enable_endpoint_discovery": False, "connection_verify": False}
        # One client per process: it pools connections and retries throttled (429) calls for a bounded time.
        self.client = CosmosClient(
            settings.cosmos_endpoint,
            credential=credential,
            consistency_level="Session",
            retry_total=5,
            retry_backoff_max=10,
            raw_response_hook=record_cosmos_response,
            **options,
        )
        database = self.client.get_database_client(settings.cosmos_database)
        self.users = database.get_container_client("users")
        self.videos = database.get_container_client("videos")

    async def open(self) -> None:
        await self.client.__aenter__()

    async def close(self) -> None:
        await self.client.close()
        if self.credential:
            await self.credential.close()

    async def create_containers(self) -> None:
        """Local and CI only. In Azure, Bicep creates these and the app's identity has data access only."""
        database = await self.client.create_database_if_not_exists(self.settings.cosmos_database)
        await database.create_container_if_not_exists("users", PartitionKey(path="/id"))
        await database.create_container_if_not_exists("videos", PartitionKey(path="/videoId"))

    async def ping(self) -> None:
        """Readiness: a 1 RU point read. "Not found" still proves the database answered."""
        await self._read(self.users, "health-probe", "health-probe")

    @staticmethod
    async def _read(container, item: str, partition: str) -> dict | None:
        try:
            return await container.read_item(item=item, partition_key=partition)
        except CosmosResourceNotFoundError:
            return None

    @staticmethod
    async def _query(container, query: str, parameters: dict | None = None, **options) -> list:
        items = container.query_items(
            query=query, parameters=[{"name": k, "value": v} for k, v in (parameters or {}).items()], **options
        )
        return [item async for item in items]

    # --- Users --------------------------------------------------------------------
    async def create_user(self, username: str, email: str, password_hash: str) -> dict:
        """Usernames are unique because they are the ID. Emails are unique through a reservation item.

        The two items are in different partitions, so they cannot share a transaction. The reservation is
        written first and removed again if the username turns out to be taken.
        """
        key = username.lower()
        try:
            await self.users.create_item({"id": email_id(email), "type": "email", "username": key})
        except CosmosResourceExistsError as exc:
            raise EmailTaken from exc
        user = {
            "id": key,
            "type": "user",
            "uid": uuid.uuid4().hex,
            "username": username,
            "email": email,
            "bio": "",
            "password_hash": password_hash,
            "date_joined": timestamp(),
        }
        try:
            return await self.users.create_item(user)
        except CosmosResourceExistsError as exc:
            await self._delete(self.users, email_id(email), email_id(email))
            raise UsernameTaken from exc

    async def get_user(self, username: str) -> dict | None:
        if not USERNAME.fullmatch(username):
            return None
        key = username.lower()
        return await self._read(self.users, key, key)

    async def update_user(self, username: str, changes: dict) -> dict | None:
        """Read-modify-write protected by the ETag: a concurrent edit is retried, never overwritten."""
        for attempt in range(3):
            user = await self.get_user(username)
            if user is None:
                return None
            old_email, new_email = user["email"], changes.get("email", user["email"])
            if new_email != old_email:
                try:
                    await self.users.create_item({"id": email_id(new_email), "type": "email", "username": user["id"]})
                except CosmosResourceExistsError as exc:
                    raise EmailTaken from exc
            try:
                updated = await self.users.replace_item(
                    item=user["id"],
                    body={**user, **changes},
                    etag=user["_etag"],
                    match_condition=MatchConditions.IfNotModified,
                )
            except CosmosHttpResponseError as exc:
                if new_email != old_email:
                    await self._delete(self.users, email_id(new_email), email_id(new_email))
                if exc.status_code == 412 and attempt < 2:
                    continue
                raise
            if new_email != old_email:
                await self._delete(self.users, email_id(old_email), email_id(old_email))
            return updated
        return None

    async def author_statistics(self, author_id: str) -> dict:
        where = "FROM c WHERE c.type = 'video' AND c.author_id = @author AND c.visible = true"
        counts, likes = await asyncio.gather(
            self._query(self.videos, f"SELECT VALUE COUNT(1) {where}", {"@author": author_id}),
            self._query(self.videos, f"SELECT VALUE SUM(c.like_count) {where}", {"@author": author_id}),
        )
        return {
            "video_count": int(counts[0]) if counts else 0,
            "total_likes": int(likes[0]) if likes and isinstance(likes[0], int | float) else 0,
        }

    # --- Videos -------------------------------------------------------------------
    async def create_video(self, video_id: str, author: dict, fields: dict) -> dict:
        created = timestamp()
        video = {
            "id": video_id,
            "videoId": video_id,
            "type": "video",
            **author,
            **fields,
            "thumbnail_blob_name": "",
            "tags": [],
            "ai_caption": "",
            "status": "processing",
            "processing_error": "",
            "is_flagged": False,
            # visible = ready and not flagged. One indexed flag keeps the busiest query simple.
            "visible": False,
            "like_count": 0,
            "comment_count": 0,
            "created_at": created,
            "sort_key": sort_key(created, video_id),
        }
        try:
            return await self.videos.create_item(video)
        except CosmosResourceExistsError as exc:
            raise AlreadyExists from exc

    async def get_video(self, video_id: str) -> dict | None:
        return await self._read(self.videos, video_id, video_id)

    async def patch_item(self, video_id: str, item_id: str, changes: dict) -> dict | None:
        """Change only the named fields, so a worker update cannot undo a like made at the same moment."""
        operations = [{"op": "set", "path": f"/{name}", "value": value} for name, value in changes.items()]
        try:
            return await self.videos.patch_item(item=item_id, partition_key=video_id, patch_operations=operations)
        except CosmosResourceNotFoundError:
            return None

    async def patch_video(self, video_id: str, changes: dict) -> dict | None:
        return await self.patch_item(video_id, video_id, changes)

    async def feed(self, viewer_id: str | None, author: str | None, cursor: str | None, limit: int) -> list[dict]:
        """Newest first, by keyset: page 100 costs the same as page 1, unlike OFFSET pagination."""
        conditions, parameters = ["c.type = 'video'"], {}
        if viewer_id:
            conditions.append("(c.visible = true OR c.author_id = @viewer)")
            parameters["@viewer"] = viewer_id
        else:
            conditions.append("c.visible = true")
        if author:
            conditions.append("c.author_key = @author")
            parameters["@author"] = author.lower()
        if cursor:
            conditions.append("c.sort_key < @cursor")
            parameters["@cursor"] = cursor
        query = f"SELECT TOP {int(limit)} * FROM c WHERE {' AND '.join(conditions)} ORDER BY c.sort_key DESC"
        return await self._query(self.videos, query, parameters)

    async def delete_video(self, video_id: str) -> None:
        await self._delete(self.videos, video_id, video_id)

    async def delete_partition(self, video_id: str) -> None:
        """Remove the video first (so nothing new can be added), then its likes and comments."""
        await self.delete_video(video_id)
        ids = await self._query(self.videos, "SELECT VALUE c.id FROM c", partition_key=video_id)
        for start in range(0, len(ids), 10):
            await asyncio.gather(*(self._delete(self.videos, i, video_id) for i in ids[start : start + 10]))

    @staticmethod
    async def _delete(container, item: str, partition: str) -> None:
        try:
            await container.delete_item(item=item, partition_key=partition)
        except CosmosResourceNotFoundError:
            pass

    # --- Likes ----------------------------------------------------------------------
    async def set_like(self, video_id: str, user_id: str, liked: bool) -> int | None:
        """Idempotent. The like's ID is derived from the user, so a second like conflicts (409) and the
        whole batch, including the counter change, is rolled back. Returns the count, or None if no video."""
        like_id = f"like:{user_id}"
        if liked:
            item = {
                "id": like_id, "videoId": video_id, "type": "like", "author_id": user_id, "created_at": timestamp()
            }  # fmt: skip
            first, expected = ("create", (item,)), 409
        else:
            first, expected = ("delete", (like_id,)), 404
        count = ("patch", (video_id, [{"op": "incr", "path": "/like_count", "value": 1 if liked else -1}]))
        try:
            await self.videos.execute_item_batch([first, count], partition_key=video_id)
        except CosmosBatchOperationError as exc:
            if failed_status(exc) not in (expected, 404):
                raise
        video = await self.get_video(video_id)
        return video["like_count"] if video else None

    async def liked_video_ids(self, user_id: str, video_ids: list[str]) -> set[str]:
        """One cheap point read per video on the page, run concurrently."""
        likes = await asyncio.gather(*(self._read(self.videos, f"like:{user_id}", v) for v in video_ids))
        return {video_id for video_id, like in zip(video_ids, likes, strict=True) if like}

    # --- Comments -------------------------------------------------------------------
    async def add_comment(self, video_id: str, author: dict, text: str) -> dict | None:
        created = timestamp()
        # The ID contains the video's ID, so DELETE /comments/<id>/ can find the partition directly.
        comment_id = f"{video_id}-{uuid.uuid4().hex}"
        comment = {
            "id": comment_id,
            "videoId": video_id,
            "type": "comment",
            **author,
            "text": text,
            "sentiment": "pending",
            "sentiment_score": None,
            "created_at": created,
            "sort_key": sort_key(created, comment_id),
        }
        count = ("patch", (video_id, [{"op": "incr", "path": "/comment_count", "value": 1}]))
        try:
            await self.videos.execute_item_batch([("create", (comment,)), count], partition_key=video_id)
        except CosmosBatchOperationError as exc:
            if failed_status(exc) == 404:
                return None
            raise
        return comment

    async def get_comment(self, comment_id: str) -> dict | None:
        item = await self._read(self.videos, comment_id, comment_id.split("-")[0])
        return item if item and item.get("type") == "comment" else None

    async def comments(self, video_id: str, cursor: str | None, limit: int) -> list[dict]:
        condition, parameters = "", {}
        if cursor:
            condition, parameters = " AND c.sort_key < @cursor", {"@cursor": cursor}
        query = f"SELECT TOP {int(limit)} * FROM c WHERE c.type = 'comment'{condition} ORDER BY c.sort_key DESC"
        return await self._query(self.videos, query, parameters, partition_key=video_id)

    async def delete_comment(self, comment: dict) -> None:
        video_id = comment["videoId"]
        count = ("patch", (video_id, [{"op": "incr", "path": "/comment_count", "value": -1}]))
        try:
            await self.videos.execute_item_batch([("delete", (comment["id"],)), count], partition_key=video_id)
        except CosmosBatchOperationError as exc:
            if failed_status(exc) != 404:  # 404 = somebody else deleted it first
                raise

    # --- Recovery -------------------------------------------------------------------
    async def stale_work(self, older_than_minutes: int, limit: int = 100) -> list[dict]:
        """Items whose job was lost, for example because the queue was unavailable when they were saved."""
        cutoff = timestamp(datetime.now(UTC) - timedelta(minutes=older_than_minutes))
        fields = f"SELECT TOP {int(limit)} c.id, c.videoId, c.type FROM c"
        videos, comments = await asyncio.gather(
            self._query(
                self.videos,
                f"{fields} WHERE c.type = 'video' AND c.status = 'processing' AND c.created_at < @cutoff",
                {"@cutoff": cutoff},
            ),
            self._query(
                self.videos,
                f"{fields} WHERE c.type = 'comment' AND c.sentiment = 'pending' AND c.created_at < @cutoff",
                {"@cutoff": cutoff},
            ),
        )
        return videos + comments
