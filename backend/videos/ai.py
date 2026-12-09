"""Azure AI services integration (advanced features).

* Sentiment analysis of comments  -> Azure AI Language
* Tags, caption and moderation of video thumbnails -> Azure AI Vision

Both are optional: if the endpoint/key is not configured, or the service is
slow/unavailable, the functions return a neutral result so core features
(uploading, commenting) keep working - graceful degradation.
"""
from __future__ import annotations

import logging

import requests
from django.conf import settings

logger = logging.getLogger(__name__)

LANGUAGE_API_VERSION = "2023-04-01"
MIN_TAG_CONFIDENCE = 0.7
MAX_TAGS = 8


def analyze_sentiment(text: str) -> tuple[str, float | None]:
    """Return (label, confidence) where label is positive/neutral/negative/mixed/unknown."""
    endpoint, key = settings.AZURE_LANGUAGE_ENDPOINT, settings.AZURE_LANGUAGE_KEY
    if not endpoint or not key:
        return "unknown", None
    url = f"{endpoint.rstrip('/')}/language/:analyze-text?api-version={LANGUAGE_API_VERSION}"
    body = {
        "kind": "SentimentAnalysis",
        "analysisInput": {"documents": [{"id": "1", "language": "en", "text": text[:5000]}]},
    }
    try:
        response = requests.post(
            url,
            json=body,
            headers={"Ocp-Apim-Subscription-Key": key},
            timeout=settings.AI_TIMEOUT_SECONDS,
        )
        response.raise_for_status()
        document = response.json()["results"]["documents"][0]
        label = document["sentiment"]
        score = document.get("confidenceScores", {}).get(label)
        return label, score
    except (requests.RequestException, KeyError, IndexError, ValueError) as exc:
        logger.warning("Sentiment analysis unavailable: %s", exc)
        return "unknown", None


def analyze_image(image_bytes: bytes) -> dict | None:
    """Return {"tags": [...], "caption": str, "flagged": bool} or None if unavailable."""
    endpoint, key = settings.AZURE_VISION_ENDPOINT, settings.AZURE_VISION_KEY
    if not endpoint or not key or not image_bytes:
        return None
    url = f"{endpoint.rstrip('/')}/vision/v3.2/analyze?visualFeatures=Tags,Description,Adult"
    try:
        response = requests.post(
            url,
            data=image_bytes,
            headers={"Ocp-Apim-Subscription-Key": key, "Content-Type": "application/octet-stream"},
            timeout=settings.AI_TIMEOUT_SECONDS,
        )
        response.raise_for_status()
        data = response.json()
    except (requests.RequestException, ValueError) as exc:
        logger.warning("Image analysis unavailable: %s", exc)
        return None

    tags = [
        tag["name"]
        for tag in sorted(data.get("tags", []), key=lambda t: t.get("confidence", 0), reverse=True)
        if tag.get("confidence", 0) >= MIN_TAG_CONFIDENCE
    ][:MAX_TAGS]
    captions = data.get("description", {}).get("captions", [])
    adult = data.get("adult", {})
    return {
        "tags": tags,
        "caption": captions[0]["text"][:300] if captions else "",
        "flagged": bool(adult.get("isAdultContent") or adult.get("isGoryContent")),
    }
