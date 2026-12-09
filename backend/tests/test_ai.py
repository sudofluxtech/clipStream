import requests

from videos import ai


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self.payload


def configure(settings):
    settings.AZURE_LANGUAGE_ENDPOINT = "https://lang.test"
    settings.AZURE_LANGUAGE_KEY = "key"
    settings.AZURE_VISION_ENDPOINT = "https://vision.test"
    settings.AZURE_VISION_KEY = "key"


def test_sentiment_unknown_when_not_configured(settings):
    settings.AZURE_LANGUAGE_ENDPOINT = ""
    assert ai.analyze_sentiment("great") == ("unknown", None)


def test_sentiment_parses_service_response(settings, monkeypatch):
    configure(settings)
    payload = {
        "results": {
            "documents": [
                {"id": "1", "sentiment": "negative", "confidenceScores": {"positive": 0.01, "negative": 0.97}}
            ]
        }
    }
    monkeypatch.setattr(ai.requests, "post", lambda *a, **k: FakeResponse(payload))
    assert ai.analyze_sentiment("awful") == ("negative", 0.97)


def test_sentiment_degrades_gracefully_on_timeout(settings, monkeypatch):
    configure(settings)

    def boom(*args, **kwargs):
        raise requests.Timeout("slow")

    monkeypatch.setattr(ai.requests, "post", boom)
    assert ai.analyze_sentiment("hello") == ("unknown", None)


def test_image_analysis_parses_tags_caption_and_moderation(settings, monkeypatch):
    configure(settings)
    payload = {
        "tags": [{"name": "dog", "confidence": 0.99}, {"name": "blurry", "confidence": 0.2}],
        "description": {"captions": [{"text": "a dog on grass", "confidence": 0.9}]},
        "adult": {"isAdultContent": False, "isGoryContent": False},
    }
    monkeypatch.setattr(ai.requests, "post", lambda *a, **k: FakeResponse(payload))
    assert ai.analyze_image(b"jpeg") == {"tags": ["dog"], "caption": "a dog on grass", "flagged": False}


def test_image_analysis_none_when_not_configured(settings):
    settings.AZURE_VISION_ENDPOINT = ""
    assert ai.analyze_image(b"jpeg") is None
