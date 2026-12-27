import uuid

import pytest

from app.reconcile import reconcile

MP4 = {"filename": "a.mp4", "content_type": "video/mp4", "size_bytes": 1000}


# --- Upload --------------------------------------------------------------------------
def test_upload_grant_needs_login_and_is_scoped_to_the_user(world):
    assert world.client.post("/api/videos/upload-url/", json=MP4).status_code == 401
    alice = world.user()
    video = alice.post("/api/videos/upload-url/", MP4).json()["video"]
    assert video["blob_name"].startswith(f"videos/{alice.uid}/") and video["blob_name"].endswith(".mp4")
    assert "sig=" in video["upload_url"]


def test_upload_grant_rejects_bad_type_or_size(world):
    alice = world.user()
    assert alice.post("/api/videos/upload-url/", {**MP4, "content_type": "application/x-exe"}).status_code == 400
    too_big = world.settings.max_video_bytes + 1
    assert alice.post("/api/videos/upload-url/", {**MP4, "size_bytes": too_big}).status_code == 400


def test_registering_checks_the_real_file(world):
    alice, bob = world.user(), world.user()
    missing = f"videos/{alice.uid}/{uuid.uuid4().hex}.mp4"
    assert alice.post("/api/videos/", {"title": "x", "blob_name": missing}).status_code == 400
    other = f"videos/{bob.uid}/{uuid.uuid4().hex}.mp4"
    world.storage.add(other)
    assert alice.post("/api/videos/", {"title": "stolen", "blob_name": other}).status_code == 400
    assert alice.upload(size=world.settings.max_video_bytes + 1).status_code == 400
    assert list(world.storage.blobs) == [other]  # the oversized file was removed


def test_same_upload_cannot_be_registered_twice(world):
    alice = world.user()
    alice.upload()
    name = next(iter(world.storage.blobs))
    assert alice.post("/api/videos/", {"title": "again", "blob_name": name}).status_code == 400


# --- Asynchronous processing -------------------------------------------------------------
def test_video_is_published_by_the_worker(world):
    alice = world.user()
    response = alice.upload("My clip")
    assert response.status_code == 202
    body = response.json()
    assert (body["status"], body["thumbnail_url"], body["is_owner"]) == ("processing", None, True)
    path = f"/api/videos/{body['id']}/"
    assert world.client.get(path).status_code == 404  # hidden from others until ready
    assert alice.get(path).status_code == 200

    world.run_jobs()
    ready = world.client.get(path).json()
    assert (ready["status"], ready["duration_seconds"]) == ("ready", 12.5)
    assert "thumbnails/" in ready["thumbnail_url"]


def test_processing_does_not_lose_likes_made_meanwhile(world):
    alice = world.user()
    video = alice.upload().json()["id"]
    alice.post(f"/api/videos/{video}/like/")
    world.run_jobs()
    assert alice.get(f"/api/videos/{video}/").json()["like_count"] == 1


def test_duplicate_job_changes_nothing(world):
    alice = world.user()
    video = alice.video()
    before = world.item(video)
    world.queue.jobs.append({"kind": "video", "video_id": video})
    world.run_jobs()
    assert world.item(video)["_etag"] == before["_etag"]


def test_invalid_file_is_marked_failed(world, monkeypatch):
    from app import media

    async def broken(path):
        raise media.InvalidMedia("The file is not a readable video.")

    monkeypatch.setattr("app.media.probe_duration", broken)
    alice = world.user()
    video = alice.video()
    body = alice.get(f"/api/videos/{video}/").json()
    assert body["status"] == "failed" and "readable" in body["processing_error"]
    assert world.client.get("/api/videos/").json()["results"] == []


def test_flagged_video_is_only_visible_to_its_author(world, monkeypatch):
    async def flagged(settings, image):
        return {"tags": ["outdoor"], "caption": "a beach", "flagged": True}

    monkeypatch.setattr("app.ai.analyze_image", flagged)
    alice = world.user()
    video = alice.video()
    assert world.client.get("/api/videos/").json()["results"] == []
    body = alice.get(f"/api/videos/{video}/").json()
    assert body["is_flagged"] is True and body["tags"] == ["outdoor"]


def test_lost_jobs_are_recovered_and_orphans_removed(world):
    alice = world.user()
    world.queue.broken = True
    response = alice.upload()
    assert response.status_code == 202  # a queue outage does not fail the upload
    world.queue.broken = False
    world.storage.add("videos/x/" + "0" * 32 + ".mp4")  # uploaded, never registered

    settings = world.settings.model_copy(update={"stale_after_minutes": 0})
    result = world.call(reconcile, settings, world.store, world.storage, world.queue)
    assert result == {"requeued": 1, "orphans_deleted": 1}
    world.run_jobs()
    assert alice.get(f"/api/videos/{response.json()['id']}/").json()["status"] == "ready"


# --- Feed ------------------------------------------------------------------------------------
def test_feed_pages_are_complete_and_ordered(world):
    alice = world.user()
    created = [alice.video(f"clip {i}") for i in range(12)]
    seen, path = [], "/videos/?page_size=5"
    while path:
        page = world.client.get(f"/api{path}").json()
        seen += [video["id"] for video in page["results"]]
        path = page["next"]
    assert seen == created[::-1]
    assert world.client.get("/api/videos/?cursor=%27%20OR%201=1").status_code == 400


def test_feed_filter_and_likes(world):
    alice, bob = world.user("alice"), world.user("bob")
    first, second = alice.video(), bob.video()
    bob.post(f"/api/videos/{first}/like/")
    assert [v["id"] for v in world.client.get("/api/videos/?author=Bob").json()["results"]] == [second]
    liked = {v["id"]: v["liked_by_me"] for v in bob.get("/api/videos/").json()["results"]}
    assert liked == {first: True, second: False}


# --- Likes and comments -----------------------------------------------------------------------
def test_like_is_idempotent_and_reversible(world):
    alice, bob = world.user(), world.user()
    path = f"/api/videos/{alice.video()}/like/"
    assert world.client.post(path).status_code == 401
    assert bob.post(path).json() == {"liked": True, "like_count": 1}
    assert bob.post(path).json() == {"liked": True, "like_count": 1}
    assert alice.post(path).json()["like_count"] == 2
    assert bob.delete(path).json() == {"liked": False, "like_count": 1}
    assert bob.delete(path).json() == {"liked": False, "like_count": 1}


def test_comment_sentiment_is_added_by_the_worker(world, monkeypatch):
    async def positive(settings, text):
        return "positive", 0.98

    monkeypatch.setattr("app.ai.analyze_sentiment", positive)
    alice, bob = world.user(), world.user()
    path = f"/api/videos/{alice.video()}/comments/"
    response = bob.post(path, {"text": " Love this! "})
    assert response.status_code == 201 and response.json()["sentiment"] == "pending"
    world.run_jobs()
    comment = world.client.get(path).json()["results"][0]
    assert (comment["text"], comment["sentiment"], comment["sentiment_score"]) == ("Love this!", "positive", 0.98)
    assert bob.post(path, {"text": "   "}).status_code == 400


def test_comment_deletion_rights_and_count(world):
    alice, bob, stranger = world.user(), world.user(), world.user()
    video = alice.video()
    comment = bob.post(f"/api/videos/{video}/comments/", {"text": "hmm"}).json()["id"]
    assert world.item(video)["comment_count"] == 1
    assert stranger.delete(f"/api/comments/{comment}/").status_code == 403
    assert alice.delete(f"/api/comments/{comment}/").status_code == 204  # the video's owner may moderate
    assert alice.delete(f"/api/comments/{comment}/").status_code == 404
    assert world.item(video)["comment_count"] == 0


def test_comment_pages(world):
    alice = world.user()
    path = f"/api/videos/{alice.video()}/comments/"
    for i in range(22):
        alice.post(path, {"text": f"c{i}"})
    first = world.client.get(path).json()
    second = world.client.get(f"/api{first['next']}").json()
    assert (len(first["results"]), len(second["results"]), second["next"]) == (20, 2, None)


# --- Ownership and deletion --------------------------------------------------------------------
def test_only_the_owner_can_edit(world):
    alice, bob = world.user(), world.user()
    path = f"/api/videos/{alice.video()}/"
    assert bob.patch(path, {"title": "x"}).status_code == 403
    assert bob.delete(path).status_code == 403
    assert alice.patch(path, {"title": "Renamed"}).json()["title"] == "Renamed"
    assert alice.patch(path, {"title": " "}).status_code == 400


def test_delete_removes_files_likes_and_comments(world):
    alice, bob = world.user(), world.user()
    video = alice.video()
    bob.post(f"/api/videos/{video}/like/")
    comment = bob.post(f"/api/videos/{video}/comments/", {"text": "bye"}).json()["id"]
    world.run_jobs()
    assert alice.delete(f"/api/videos/{video}/").status_code == 204
    assert alice.get(f"/api/videos/{video}/").status_code == 404  # immediately
    world.run_jobs()
    assert world.storage.blobs == {}
    assert world.call(world.store.get_comment, comment) is None
    assert world.call(world.store.liked_video_ids, bob.uid, [video]) == set()


def test_delete_changes_nothing_when_the_queue_is_down(world):
    alice = world.user()
    video = alice.video()
    world.queue.broken = True
    assert alice.delete(f"/api/videos/{video}/").status_code == 503
    assert alice.get(f"/api/videos/{video}/").status_code == 200


@pytest.mark.parametrize("bad", ["1", "x" * 32, "like:abc"])
def test_malformed_ids_are_not_found(world, bad):
    assert world.client.get(f"/api/videos/{bad}/").status_code == 404
    assert world.user().delete(f"/api/comments/{bad}/").status_code == 404
