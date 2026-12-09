import re

from django.conf import settings
from rest_framework import serializers

from . import storage
from .models import Comment, Video


class UploadUrlRequestSerializer(serializers.Serializer):
    filename = serializers.CharField(max_length=255)
    content_type = serializers.ChoiceField(choices=list(settings.ALLOWED_VIDEO_TYPES))
    size_bytes = serializers.IntegerField(min_value=1, max_value=settings.MAX_VIDEO_BYTES)


class VideoCreateSerializer(serializers.Serializer):
    title = serializers.CharField(max_length=100)
    description = serializers.CharField(max_length=500, required=False, allow_blank=True, default="")
    blob_name = serializers.CharField(max_length=300)
    thumbnail_blob_name = serializers.CharField(max_length=300, required=False, allow_blank=True, default="")
    duration_seconds = serializers.FloatField(
        required=False, allow_null=True, min_value=0, max_value=settings.MAX_VIDEO_SECONDS
    )

    def validate_blob_name(self, value):
        # Users may only register blobs inside their own server-generated prefix,
        # so nobody can "claim" another user's upload.
        user_id = self.context["request"].user.id
        extensions = "|".join(settings.ALLOWED_VIDEO_TYPES.values())
        if not re.fullmatch(rf"videos/{user_id}/[0-9a-f]{{32}}\.({extensions})", value):
            raise serializers.ValidationError("Invalid video reference.")
        if Video.objects.filter(blob_name=value).exists():
            raise serializers.ValidationError("This upload has already been registered.")
        return value

    def validate_thumbnail_blob_name(self, value):
        if not value:
            return ""
        user_id = self.context["request"].user.id
        if not re.fullmatch(rf"thumbnails/{user_id}/[0-9a-f]{{32}}\.jpg", value):
            raise serializers.ValidationError("Invalid thumbnail reference.")
        return value


class VideoUpdateSerializer(serializers.ModelSerializer):
    class Meta:
        model = Video
        fields = ("title", "description")


class VideoSerializer(serializers.ModelSerializer):
    author = serializers.CharField(source="author.username", read_only=True)
    video_url = serializers.SerializerMethodField()
    thumbnail_url = serializers.SerializerMethodField()
    liked_by_me = serializers.SerializerMethodField()
    is_owner = serializers.SerializerMethodField()

    class Meta:
        model = Video
        fields = (
            "id",
            "author",
            "title",
            "description",
            "video_url",
            "thumbnail_url",
            "content_type",
            "duration_seconds",
            "tags",
            "ai_caption",
            "is_flagged",
            "like_count",
            "comment_count",
            "liked_by_me",
            "is_owner",
            "created_at",
        )
        read_only_fields = fields

    def get_video_url(self, obj):
        return storage.get_storage().read_url(obj.blob_name)

    def get_thumbnail_url(self, obj):
        return storage.get_storage().read_url(obj.thumbnail_blob_name) if obj.thumbnail_blob_name else None

    def get_liked_by_me(self, obj):
        # Annotated in the queryset (EXISTS subquery) - avoids one query per video.
        return bool(getattr(obj, "liked_by_me", False))

    def get_is_owner(self, obj):
        request = self.context.get("request")
        return bool(request and request.user.is_authenticated and request.user.id == obj.author_id)


class CommentCreateSerializer(serializers.Serializer):
    text = serializers.CharField(max_length=500)


class CommentSerializer(serializers.ModelSerializer):
    author = serializers.CharField(source="author.username", read_only=True)
    can_delete = serializers.SerializerMethodField()

    class Meta:
        model = Comment
        fields = ("id", "author", "text", "sentiment", "sentiment_score", "created_at", "can_delete")
        read_only_fields = fields

    def get_can_delete(self, obj):
        request = self.context.get("request")
        if not request or not request.user.is_authenticated:
            return False
        return request.user.id in (obj.author_id, obj.video.author_id)
