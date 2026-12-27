"""Fast tests that need no database."""
import json
from types import SimpleNamespace

import httpx
import pytest

from app import ai
from app.config import Settings
from app.errors import ApiError
from app.main import create_app
from app.security import RateLimit, client_ip
from app.storage import BlobStorage
from app.worker import handle_message

AZURITE = (
    "DefaultEndpointsProtocol=http;AccountName=devstoreaccount1;"
    "AccountKey=Eby8vdM02xNOcqFlqUwJPLlmEtlCDXJ1OUzFT50uSRZ6IFsuFq2UVErCz4I6tq/K1SZFPTOtr/KBHBeksoGMGw==;"
    "BlobEndpoint=http://azurite:10000/devstoreaccount1;"
)


@pytest.fixture
def ai_settings():
    return Settings(
        azure_language_endpoint="https://lang.test", azure_language_key="k",
        azure_vision_endpoint="https://vision.test", azure_vision_key="k",
    )  # fmt: skip


REAL_CLIENT = httpx.AsyncClient


def respond(monkeypatch, handler):
    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(ai.httpx, "AsyncClient", lambda **kw: REAL_CLIENT(transport=transport, **kw))


async def test_sentiment_is_parsed(ai_settings, monkeypatch):
    document = {"id": "1", "sentiment": "negative", "confidenceScores": {"positive": 0.01, "negative": 0.97}}
    respond(monkeypatch, lambda request: httpx.Response(200, json={"results": {"documents": [document]}}))
    assert await ai.analyze_sentiment(ai_settings, "awful") == ("negative", 0.97)


async def test_ai_failures_degrade_gracefully(ai_settings, monkeypatch):
    def slow(request):
        raise httpx.ReadTimeout("slow")

    respond(monkeypatch, slow)
    assert await ai.analyze_sentiment(ai_settings, "hello") == ("unknown", None)
    respond(monkeypatch, lambda request: httpx.Response(429))
    assert await ai.analyze_image(ai_settings, b"jpeg") is None


async def test_image_analysis_is_parsed(ai_settings, monkeypatch):
    payload = {
        "tags": [{"name": "blurry", "confidence": 0.2}, {"name": "dog", "confidence": 0.99}],
        "description": {"captions": [{"text": "a dog on grass"}]},
        "adult": {"isAdultContent": False, "isGoryContent": True},
    }
    respond(monkeypatch, lambda request: httpx.Response(200, json=payload))
    expected = {"tags": ["dog"], "caption": "a dog on grass", "flagged": True}
    assert await ai.analyze_image(ai_settings, b"jpeg") == expected


def fake_request(settings, forwarded=""):
    state = SimpleNamespace(state=SimpleNamespace(settings=settings))
    return SimpleNamespace(app=state, headers={"x-forwarded-for": forwarded}, client=SimpleNamespace(host="10.0.0.1"))


def test_client_ip_ignores_forged_entries_and_ports():
    settings = Settings(trusted_proxies=1)
    assert client_ip(fake_request(settings, "1.1.1.1, 203.0.113.7:51234")) == "203.0.113.7"
    assert client_ip(fake_request(settings)) == "10.0.0.1"


async def test_rate_limit_is_per_client():
    limit, settings = RateLimit(calls=2, seconds=60), Settings()
    for _ in range(2):
        await limit(fake_request(settings, "203.0.113.7"))
    with pytest.raises(ApiError) as blocked:
        await limit(fake_request(settings, "203.0.113.7"))
    assert blocked.value.status == 429
    await limit(fake_request(settings, "203.0.113.8"))


def test_api_refuses_to_start_with_a_weak_secret():
    with pytest.raises(RuntimeError):
        create_app(Settings(jwt_secret="short"))


async def test_upload_link_can_only_create():
    storage = BlobStorage(
        Settings(azure_storage_connection_string=AZURITE, azure_storage_public_url="http://localhost:10000/devstoreaccount1")
    )
    link = await storage.upload_url("videos/u/v.mp4")
    assert link.startswith("http://localhost:10000/devstoreaccount1/media/videos/u/v.mp4?") and "&sp=c&" in link
    assert "&sp=r&" in await storage.read_url("videos/u/v.mp4")
    await storage.close()


class RecordingQueue:
    def __init__(self):
        self.events = []

    async def complete(self, message):
        self.events.append("complete")

    async def retry_later(self, message, seconds):
        self.events.append(f"retry in {seconds}")

    async def move_to_poison(self, message):
        self.events.append("poison")


class StubJobs:
    def __init__(self, error=None):
        self.error, self.gave_up = error, False

    async def run(self, job):
        if self.error:
            raise self.error

    async def give_up(self, job):
        self.gave_up = True


@pytest.mark.parametrize(
    ("content", "error", "attempt", "events", "gave_up"),
    [
        (json.dumps({"kind": "video", "video_id": "v"}), None, 1, ["complete"], False),
        (json.dumps({"kind": "video", "video_id": "v"}), OSError("down"), 1, ["retry in 10"], False),
        (json.dumps({"kind": "video", "video_id": "v"}), OSError("down"), 4, ["poison"], True),
        (json.dumps({"kind": "video", "video_id": "v"}), None, 5, ["poison"], True),
        ("not json", None, 1, ["poison"], True),
    ],
    ids=["success", "retry", "last attempt", "crashed on every attempt", "unreadable"],
)
async def test_worker_message_handling(content, error, attempt, events, gave_up):
    queue, jobs = RecordingQueue(), StubJobs(error)
    await handle_message(SimpleNamespace(content=content, dequeue_count=attempt), queue, jobs, max_attempts=4)
    assert (queue.events, jobs.gave_up) == (events, gave_up)
