"""Azure AI integration, called only by the worker so slow AI calls never hold up a user's request.

* Sentiment of comments              -> Azure AI Language
* Tags, caption, moderation of frames -> Azure AI Vision

If a service is not configured, or fails, a neutral result is returned and the core features carry on.
"""
import logging

import httpx

from .config import Settings
from .observability import log

LANGUAGE_API_VERSION = "2023-04-01"
MIN_TAG_CONFIDENCE = 0.7
MAX_TAGS = 8


async def _post(settings: Settings, url: str, key: str, **kwargs) -> dict:
    headers = {"Ocp-Apim-Subscription-Key": key, **kwargs.pop("headers", {})}
    async with httpx.AsyncClient(timeout=settings.ai_timeout_seconds) as client:
        response = await client.post(url, headers=headers, **kwargs)
        response.raise_for_status()
        return response.json()


async def analyze_sentiment(settings: Settings, text: str) -> tuple[str, float | None]:
    """Return (label, confidence); label is positive, neutral, negative, mixed or unknown."""
    endpoint, key = settings.azure_language_endpoint, settings.azure_language_key
    if not endpoint or not key:
        return "unknown", None
    url = f"{endpoint.rstrip('/')}/language/:analyze-text?api-version={LANGUAGE_API_VERSION}"
    body = {
        "kind": "SentimentAnalysis",
        "analysisInput": {"documents": [{"id": "1", "language": "en", "text": text}]},
    }
    try:
        data = await _post(settings, url, key, json=body)
        document = data["results"]["documents"][0]
        label = document["sentiment"]
        return label, document.get("confidenceScores", {}).get(label)
    except (httpx.HTTPError, KeyError, IndexError, ValueError) as exc:
        log("sentiment analysis unavailable", logging.WARNING, error=type(exc).__name__)
        return "unknown", None


async def analyze_image(settings: Settings, image: bytes) -> dict | None:
    """Return {"tags", "caption", "flagged"}, or None if the service is unavailable."""
    endpoint, key = settings.azure_vision_endpoint, settings.azure_vision_key
    if not endpoint or not key:
        return None
    url = f"{endpoint.rstrip('/')}/vision/v3.2/analyze?visualFeatures=Tags,Description,Adult"
    try:
        data = await _post(
            settings, url, key, content=image, headers={"Content-Type": "application/octet-stream"}
        )
    except (httpx.HTTPError, ValueError) as exc:
        log("image analysis unavailable", logging.WARNING, error=type(exc).__name__)
        return None
    tags = sorted(data.get("tags", []), key=lambda tag: tag.get("confidence", 0), reverse=True)
    captions = data.get("description", {}).get("captions", [])
    adult = data.get("adult", {})
    return {
        "tags": [tag["name"] for tag in tags if tag.get("confidence", 0) >= MIN_TAG_CONFIDENCE][:MAX_TAGS],
        "caption": captions[0]["text"][:300] if captions else "",
        "flagged": bool(adult.get("isAdultContent") or adult.get("isGoryContent")),
    }
