"""API tests run against a real Cosmos DB emulator, so batches, patches and queries are truly exercised.
Blob Storage, the queue, FFmpeg and Azure AI are replaced with small in-memory fakes."""
import itertools
import json
import os
import uuid

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.jobs import Jobs
from app.main import create_app

PASSWORD = "S3cure-pass-123!"


@pytest.fixture(scope="session")
def settings():
    return Settings(
        jwt_secret="test-only-secret-that-is-long-enough-0123456789",
        cosmos_endpoint=os.environ.get("COSMOS_ENDPOINT", "http://localhost:8081"),
        cosmos_key=os.environ.get("COSMOS_KEY", "unset"),
        cosmos_database="clipstream-test",
        cosmos_emulator=True,
        rate_limit_enabled=False,
        azure_language_endpoint="",
        azure_vision_endpoint="",
    )


class FakeStorage:
    def __init__(self):
        self.blobs = {}

    def add(self, name, size=1000, content_type="video/mp4"):
        self.blobs[name] = {"size": size, "content_type": content_type}

    async def upload_url(self, name):
        return f"https://storage.test/media/{name}?sp=c&sig=fake"

    async def read_url(self, name):
        return f"https://storage.test/media/{name}?sp=r&sig=fake"

    async def get_properties(self, name):
        return self.blobs.get(name)

    async def download_to(self, name, path):
        if name not in self.blobs:
            return False
        path.write_bytes(b"video")
        return True

    async def upload_bytes(self, name, data, content_type):
        self.add(name, len(data), content_type)

    async def delete(self, name):
        self.blobs.pop(name, None)

    async def list_older_than(self, prefix, age):
        for name in [n for n in self.blobs if n.startswith(prefix)]:
            yield name


class FakeQueue:
    def __init__(self):
        self.jobs, self.broken = [], False

    async def send(self, kind, **job):
        if self.broken:
            raise ConnectionError("queue unavailable")
        self.jobs.append(json.loads(json.dumps({"kind": kind, **job})))


class World:
    """One running application plus helpers to create users and videos quickly."""

    def __init__(self, client, settings, storage, queue):
        self.client, self.settings, self.storage, self.queue = client, settings, storage, queue
        self.store = client.app.state.store
        self.numbers = itertools.count(1)

    def call(self, function, *args):
        return self.client.portal.call(function, *args)

    def user(self, name=None):
        name = name or f"user{next(self.numbers)}"
        body = {"username": name, "email": f"{name}@example.com", "password": PASSWORD}
        response = self.client.post("/api/auth/register/", json=body)
        assert response.status_code == 201, response.text
        tokens = self.client.post("/api/auth/token/", json={"username": name, "password": PASSWORD}).json()
        return User(self, name, response.json()["id"], tokens)

    def run_jobs(self):
        jobs = Jobs(self.settings, self.store, self.storage)
        while self.queue.jobs:
            self.call(jobs.run, self.queue.jobs.pop(0))

    def item(self, video_id):
        return self.call(self.store.get_video, video_id)


class User:
    def __init__(self, world, name, uid, tokens):
        self.world, self.name, self.uid, self.tokens = world, name, uid, tokens

    def request(self, method, path, **kwargs):
        headers = {"Authorization": f"Bearer {self.tokens['access']}"}
        return self.world.client.request(method, path, headers=headers, **kwargs)

    def get(self, path):
        return self.request("GET", path)

    def post(self, path, body=None):
        return self.request("POST", path, json=body)

    def patch(self, path, body):
        return self.request("PATCH", path, json=body)

    def delete(self, path):
        return self.request("DELETE", path)

    def upload(self, title="Clip", **blob):
        """Upload a file and register it, without running the worker."""
        name = f"videos/{self.uid}/{uuid.uuid4().hex}.mp4"
        self.world.storage.add(name, **blob)
        return self.post("/api/videos/", {"title": title, "blob_name": name})

    def video(self, title="Clip"):
        """A fully processed, visible video."""
        response = self.upload(title)
        assert response.status_code == 202, response.text
        self.world.run_jobs()
        return response.json()["id"]


@pytest.fixture(autouse=True)
def fake_media(monkeypatch):
    async def probe(path):
        return 12.5

    async def thumbnail(path, duration):
        return b"jpeg"

    monkeypatch.setattr("app.media.probe_duration", probe)
    monkeypatch.setattr("app.media.make_thumbnail", thumbnail)


@pytest.fixture(scope="session")
def application(settings):
    storage, queue = FakeStorage(), FakeQueue()
    with TestClient(create_app(settings, storage, queue)) as client:
        client.portal.call(client.app.state.store.create_containers)
        yield client, storage, queue


async def empty(store):
    for container, key in ((store.users, "id"), (store.videos, "videoId")):
        rows = [row async for row in container.query_items(f"SELECT c.id, c.{key} FROM c", parameters=[])]
        for row in rows:
            await container.delete_item(row["id"], partition_key=row[key])


@pytest.fixture
def world(application, settings):
    client, storage, queue = application
    client.portal.call(empty, client.app.state.store)
    storage.blobs.clear()
    queue.jobs.clear()
    queue.broken = False
    return World(client, settings, storage, queue)
