import uuid

import pytest
from rest_framework.test import APIClient

from accounts.models import User
from videos.models import Video

PASSWORD = "S3cure-pass-123!"


class FakeStorage:
    """In-memory stand-in for Azure Blob Storage so tests need no cloud access."""

    def __init__(self):
        self.blobs = {}
        self.container = "media"

    def add(self, name, size=1000, content_type="video/mp4"):
        self.blobs[name] = {"size": size, "content_type": content_type}

    def upload_url(self, name):
        return f"https://storage.test/media/{name}?sp=cw&sig=fake"

    def read_url(self, name):
        return f"https://storage.test/media/{name}?sp=r&sig=fake"

    def get_properties(self, name):
        return self.blobs.get(name)

    def download_bytes(self, name):
        return b"\xff\xd8fake-jpeg"

    def delete(self, name):
        self.blobs.pop(name, None)


@pytest.fixture(autouse=True)
def fake_storage(monkeypatch):
    fake = FakeStorage()
    monkeypatch.setattr("videos.storage.get_storage", lambda: fake)
    return fake


@pytest.fixture
def api_client():
    return APIClient()


@pytest.fixture
def user(db):
    return User.objects.create_user(username="owner", email="owner@example.com", password=PASSWORD)


@pytest.fixture
def other_user(db):
    return User.objects.create_user(username="viewer", email="viewer@example.com", password=PASSWORD)


def client_for(user):
    client = APIClient()
    client.force_authenticate(user)
    return client


@pytest.fixture
def auth_client(user):
    return client_for(user)


@pytest.fixture
def make_video(fake_storage):
    def _make(author, **overrides):
        blob = f"videos/{author.id}/{uuid.uuid4().hex}.mp4"
        fake_storage.add(blob)
        fields = {"title": "Clip", "blob_name": blob, "content_type": "video/mp4", "size_bytes": 1000}
        fields.update(overrides)
        return Video.objects.create(author=author, **fields)

    return _make


@pytest.fixture
def video(user, make_video):
    return make_video(user)
