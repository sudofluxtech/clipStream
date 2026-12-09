import uuid

import pytest
from django.conf import settings

from videos.models import Comment, Video

from .conftest import client_for

pytestmark = pytest.mark.django_db


# --- Upload authorisation (Valet Key) -------------------------------------------
def test_upload_url_requires_authentication(api_client):
    response = api_client.post(
        "/api/videos/upload-url/", {"filename": "a.mp4", "content_type": "video/mp4", "size_bytes": 10}
    )
    assert response.status_code == 401


def test_upload_url_is_scoped_to_user(auth_client, user):
    response = auth_client.post(
        "/api/videos/upload-url/",
        {"filename": "a.mp4", "content_type": "video/mp4", "size_bytes": 1000},
        format="json",
    )
    assert response.status_code == 200
    body = response.json()
    assert body["video"]["blob_name"].startswith(f"videos/{user.id}/")
    assert body["video"]["blob_name"].endswith(".mp4")
    assert body["thumbnail"]["blob_name"].startswith(f"thumbnails/{user.id}/")
    assert "sig=" in body["video"]["upload_url"]


@pytest.mark.parametrize(
    "payload",
    [
        {"filename": "x.exe", "content_type": "application/x-msdownload", "size_bytes": 10},
        {"filename": "big.mp4", "content_type": "video/mp4", "size_bytes": settings.MAX_VIDEO_BYTES + 1},
    ],
)
def test_upload_url_rejects_bad_type_or_size(auth_client, payload):
    assert auth_client.post("/api/videos/upload-url/", payload, format="json").status_code == 400


# --- Creating videos --------------------------------------------------------
def test_create_video_requires_blob_to_exist(auth_client, user):
    blob = f"videos/{user.id}/{uuid.uuid4().hex}.mp4"
    response = auth_client.post("/api/videos/", {"title": "Hi", "blob_name": blob}, format="json")
    assert response.status_code == 400


def test_create_video_success(auth_client, user, fake_storage):
    blob = f"videos/{user.id}/{uuid.uuid4().hex}.mp4"
    fake_storage.add(blob, size=5000)
    response = auth_client.post(
        "/api/videos/", {"title": "My clip", "blob_name": blob, "duration_seconds": 12.5}, format="json"
    )
    assert response.status_code == 201, response.json()
    body = response.json()
    assert body["is_owner"] is True
    assert body["like_count"] == 0
    assert body["video_url"].startswith("https://storage.test/")
    assert Video.objects.get(pk=body["id"]).size_bytes == 5000


def test_cannot_register_another_users_blob(auth_client, other_user, fake_storage):
    blob = f"videos/{other_user.id}/{uuid.uuid4().hex}.mp4"
    fake_storage.add(blob)
    response = auth_client.post("/api/videos/", {"title": "Stolen", "blob_name": blob}, format="json")
    assert response.status_code == 400


def test_oversized_blob_is_rejected_and_deleted(auth_client, user, fake_storage):
    blob = f"videos/{user.id}/{uuid.uuid4().hex}.mp4"
    fake_storage.add(blob, size=settings.MAX_VIDEO_BYTES + 1)
    response = auth_client.post("/api/videos/", {"title": "Huge", "blob_name": blob}, format="json")
    assert response.status_code == 400
    assert blob not in fake_storage.blobs


def test_image_analysis_tags_and_flags_video(auth_client, api_client, user, fake_storage, monkeypatch):
    monkeypatch.setattr(
        "videos.ai.analyze_image", lambda data: {"tags": ["outdoor"], "caption": "a beach", "flagged": True}
    )
    uid = uuid.uuid4().hex
    blob, thumb = f"videos/{user.id}/{uid}.mp4", f"thumbnails/{user.id}/{uid}.jpg"
    fake_storage.add(blob)
    fake_storage.add(thumb, size=2000, content_type="image/jpeg")
    response = auth_client.post(
        "/api/videos/", {"title": "Beach", "blob_name": blob, "thumbnail_blob_name": thumb}, format="json"
    )
    assert response.status_code == 201
    assert response.json()["tags"] == ["outdoor"]
    assert response.json()["is_flagged"] is True
    # Flagged content is hidden from other users.
    assert api_client.get("/api/videos/").json()["results"] == []


# --- Feed -----------------------------------------------------------------------
def test_feed_hides_flagged_videos_from_others(api_client, user, make_video):
    make_video(user, is_flagged=True)
    make_video(user)
    assert len(api_client.get("/api/videos/").json()["results"]) == 1
    assert len(client_for(user).get("/api/videos/").json()["results"]) == 2


def test_feed_uses_cursor_pagination(api_client, user, make_video):
    for i in range(12):
        make_video(user, title=f"clip {i}")
    first = api_client.get("/api/videos/").json()
    assert len(first["results"]) == 10
    assert first["next"]
    second = api_client.get(first["next"]).json()
    assert len(second["results"]) == 2


def test_feed_filter_by_author(api_client, user, other_user, make_video):
    make_video(user)
    make_video(other_user)
    results = api_client.get("/api/videos/", {"author": other_user.username}).json()["results"]
    assert [v["author"] for v in results] == [other_user.username]


# --- Likes ------------------------------------------------------------------------
def test_like_is_idempotent_and_reversible(other_user, video):
    client = client_for(other_user)
    client.post(f"/api/videos/{video.id}/like/")
    response = client.post(f"/api/videos/{video.id}/like/")
    assert response.json() == {"liked": True, "like_count": 1}
    assert client.get(f"/api/videos/{video.id}/").json()["liked_by_me"] is True
    response = client.delete(f"/api/videos/{video.id}/like/")
    assert response.json() == {"liked": False, "like_count": 0}


def test_like_requires_authentication(api_client, video):
    assert api_client.post(f"/api/videos/{video.id}/like/").status_code == 401


# --- Comments --------------------------------------------------------------------
def test_comment_stores_sentiment(other_user, video, monkeypatch):
    monkeypatch.setattr("videos.ai.analyze_sentiment", lambda text: ("positive", 0.98))
    client = client_for(other_user)
    response = client.post(f"/api/videos/{video.id}/comments/", {"text": "Love this!"}, format="json")
    assert response.status_code == 201
    assert response.json()["sentiment"] == "positive"
    video.refresh_from_db()
    assert video.comment_count == 1
    listing = client.get(f"/api/videos/{video.id}/comments/").json()
    assert listing["results"][0]["text"] == "Love this!"


def test_comment_rejects_empty_text(other_user, video):
    response = client_for(other_user).post(f"/api/videos/{video.id}/comments/", {"text": ""}, format="json")
    assert response.status_code == 400


def test_video_owner_can_delete_any_comment(user, other_user, video):
    comment = Comment.objects.create(video=video, author=other_user, text="hmm")
    video.comment_count = 1
    video.save()
    assert client_for(user).delete(f"/api/comments/{comment.id}/").status_code == 204
    video.refresh_from_db()
    assert video.comment_count == 0


def test_stranger_cannot_delete_comment(user, other_user, make_video, db):
    from accounts.models import User

    stranger = User.objects.create_user(username="stranger", email="s@example.com", password="S3cure-pass-123!")
    video = make_video(user)
    comment = Comment.objects.create(video=video, author=other_user, text="hello")
    assert client_for(stranger).delete(f"/api/comments/{comment.id}/").status_code == 403


# --- Ownership -------------------------------------------------------------------
def test_only_owner_can_edit_or_delete(user, other_user, video, fake_storage):
    stranger = client_for(other_user)
    assert stranger.patch(f"/api/videos/{video.id}/", {"title": "x"}, format="json").status_code == 403
    assert stranger.delete(f"/api/videos/{video.id}/").status_code == 403

    owner = client_for(user)
    response = owner.patch(f"/api/videos/{video.id}/", {"title": "Renamed"}, format="json")
    assert response.status_code == 200
    assert response.json()["title"] == "Renamed"

    blob = video.blob_name
    assert owner.delete(f"/api/videos/{video.id}/").status_code == 204
    assert not Video.objects.filter(pk=video.id).exists()
    assert blob not in fake_storage.blobs
