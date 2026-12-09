from django.conf import settings
from django.db import models


class Video(models.Model):
    """Video metadata. The media bytes live in Azure Blob Storage, not in the database."""

    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="videos")
    title = models.CharField(max_length=100)
    description = models.CharField(max_length=500, blank=True)
    blob_name = models.CharField(max_length=300, unique=True)
    thumbnail_blob_name = models.CharField(max_length=300, blank=True)
    content_type = models.CharField(max_length=50)
    size_bytes = models.BigIntegerField()
    duration_seconds = models.FloatField(null=True, blank=True)
    # Filled by Azure AI Vision from the thumbnail.
    tags = models.JSONField(default=list, blank=True)
    ai_caption = models.CharField(max_length=300, blank=True)
    is_flagged = models.BooleanField(default=False)
    # Denormalised counters: the feed never has to COUNT(*) likes/comments.
    like_count = models.PositiveIntegerField(default=0)
    comment_count = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["author", "-created_at"], name="video_author_created_idx")]

    def __str__(self) -> str:
        return self.title


class Like(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="likes")
    video = models.ForeignKey(Video, on_delete=models.CASCADE, related_name="likes")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["user", "video"], name="unique_like_per_user")]


class Comment(models.Model):
    class Sentiment(models.TextChoices):
        POSITIVE = "positive", "Positive"
        NEUTRAL = "neutral", "Neutral"
        NEGATIVE = "negative", "Negative"
        MIXED = "mixed", "Mixed"
        UNKNOWN = "unknown", "Unknown"

    video = models.ForeignKey(Video, on_delete=models.CASCADE, related_name="comments")
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="comments")
    text = models.CharField(max_length=500)
    # Filled by Azure AI Language sentiment analysis.
    sentiment = models.CharField(max_length=10, choices=Sentiment.choices, default=Sentiment.UNKNOWN)
    sentiment_score = models.FloatField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["video", "-created_at"], name="comment_video_created_idx")]

    def __str__(self) -> str:
        return self.text[:50]
