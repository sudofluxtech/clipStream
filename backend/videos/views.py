import logging
import uuid

from django.conf import settings
from django.db import transaction
from django.db.models import BooleanField, Exists, F, OuterRef, Q, Value
from rest_framework import generics, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.pagination import CursorPagination
from rest_framework.permissions import IsAuthenticated, IsAuthenticatedOrReadOnly
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from . import ai, storage
from .models import Comment, Like, Video
from .permissions import IsCommentOwnerOrVideoOwner, IsOwnerOrReadOnly
from .serializers import (
    CommentCreateSerializer,
    CommentSerializer,
    UploadUrlRequestSerializer,
    VideoCreateSerializer,
    VideoSerializer,
    VideoUpdateSerializer,
)

logger = logging.getLogger(__name__)


class FeedPagination(CursorPagination):
    """Cursor (keyset) pagination: constant cost per page, unlike OFFSET which
    gets slower the deeper a user scrolls, and stable while new videos arrive."""

    page_size = 10
    max_page_size = 50
    page_size_query_param = "page_size"
    ordering = "-created_at"


class CommentPagination(CursorPagination):
    page_size = 20
    ordering = "-created_at"


class UploadUrlView(APIView):
    """POST /api/videos/upload-url/ - step 1 of an upload (Valet Key pattern).

    Validates the declared file, generates server-controlled blob names and
    returns short-lived write-only SAS URLs for the video and its thumbnail.
    """

    permission_classes = [IsAuthenticated]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "uploads"

    def post(self, request):
        serializer = UploadUrlRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        extension = settings.ALLOWED_VIDEO_TYPES[serializer.validated_data["content_type"]]
        uid = uuid.uuid4().hex
        video_blob = f"videos/{request.user.id}/{uid}.{extension}"
        thumbnail_blob = f"thumbnails/{request.user.id}/{uid}.jpg"
        store = storage.get_storage()
        return Response(
            {
                "video": {"blob_name": video_blob, "upload_url": store.upload_url(video_blob)},
                "thumbnail": {"blob_name": thumbnail_blob, "upload_url": store.upload_url(thumbnail_blob)},
                "expires_in_minutes": settings.SAS_UPLOAD_MINUTES,
                "max_bytes": settings.MAX_VIDEO_BYTES,
            }
        )


class VideoViewSet(viewsets.ModelViewSet):
    """Feed, video detail, create (step 2 of upload), edit, delete, like, comments."""

    pagination_class = FeedPagination
    lookup_value_regex = r"\d+"
    http_method_names = ["get", "post", "patch", "delete", "head", "options"]

    def get_permissions(self):
        if self.action == "like":
            return [IsAuthenticated()]
        if self.action == "comments":
            return [IsAuthenticatedOrReadOnly()]
        return [IsAuthenticatedOrReadOnly(), IsOwnerOrReadOnly()]

    def get_queryset(self):
        user = self.request.user
        queryset = Video.objects.select_related("author")
        if user.is_authenticated:
            # Flagged videos are hidden from everyone except their author.
            queryset = queryset.filter(Q(is_flagged=False) | Q(author=user)).annotate(
                liked_by_me=Exists(Like.objects.filter(video=OuterRef("pk"), user=user))
            )
        else:
            queryset = queryset.filter(is_flagged=False).annotate(
                liked_by_me=Value(False, output_field=BooleanField())
            )
        author = self.request.query_params.get("author")
        if author:
            queryset = queryset.filter(author__username=author)
        return queryset

    def get_serializer_class(self):
        if self.action == "create":
            return VideoCreateSerializer
        if self.action in ("update", "partial_update"):
            return VideoUpdateSerializer
        return VideoSerializer

    def _read(self, pk):
        video = self.get_queryset().get(pk=pk)
        return VideoSerializer(video, context=self.get_serializer_context()).data

    def create(self, request, *args, **kwargs):
        serializer = VideoCreateSerializer(data=request.data, context=self.get_serializer_context())
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        store = storage.get_storage()

        # Never trust the client: confirm the blob really exists, and check its real size/type.
        props = store.get_properties(data["blob_name"])
        if props is None:
            raise ValidationError({"blob_name": "Video file not found in storage. Upload it first."})
        if props["size"] > settings.MAX_VIDEO_BYTES or props["content_type"] not in settings.ALLOWED_VIDEO_TYPES:
            store.delete(data["blob_name"])
            raise ValidationError({"blob_name": "Uploaded file is too large or not an allowed video type."})

        thumbnail = data.get("thumbnail_blob_name", "")
        analysis = None
        if thumbnail:
            thumb_props = store.get_properties(thumbnail)
            if thumb_props is None:
                thumbnail = ""
            elif thumb_props["size"] > settings.MAX_THUMBNAIL_BYTES:
                store.delete(thumbnail)
                thumbnail = ""
            else:
                analysis = ai.analyze_image(store.download_bytes(thumbnail))

        video = Video.objects.create(
            author=request.user,
            title=data["title"],
            description=data.get("description", ""),
            blob_name=data["blob_name"],
            thumbnail_blob_name=thumbnail,
            content_type=props["content_type"],
            size_bytes=props["size"],
            duration_seconds=data.get("duration_seconds"),
            tags=analysis["tags"] if analysis else [],
            ai_caption=analysis["caption"] if analysis else "",
            is_flagged=analysis["flagged"] if analysis else False,
        )
        logger.info("Video %s created by user %s (flagged=%s)", video.pk, request.user.pk, video.is_flagged)
        return Response(self._read(video.pk), status=status.HTTP_201_CREATED)

    def update(self, request, *args, **kwargs):
        partial = kwargs.pop("partial", False)
        instance = self.get_object()
        serializer = VideoUpdateSerializer(instance, data=request.data, partial=partial)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(self._read(instance.pk))

    def perform_destroy(self, instance):
        blobs = [instance.blob_name, instance.thumbnail_blob_name]
        instance.delete()
        store = storage.get_storage()
        for blob in filter(None, blobs):
            try:
                store.delete(blob)
            except Exception:  # an orphaned blob is acceptable; a failed delete request is not
                logger.exception("Could not delete blob %s", blob)

    @action(detail=True, methods=["post", "delete"])
    def like(self, request, pk=None):
        video = self.get_object()
        with transaction.atomic():
            if request.method == "POST":
                _, created = Like.objects.get_or_create(user=request.user, video=video)
                if created:
                    Video.objects.filter(pk=video.pk).update(like_count=F("like_count") + 1)
            else:
                deleted, _ = Like.objects.filter(user=request.user, video=video).delete()
                if deleted:
                    Video.objects.filter(pk=video.pk).update(like_count=F("like_count") - 1)
        video.refresh_from_db(fields=["like_count"])
        return Response({"liked": request.method == "POST", "like_count": video.like_count})

    @action(detail=True, methods=["get", "post"])
    def comments(self, request, pk=None):
        video = self.get_object()
        if request.method == "GET":
            paginator = CommentPagination()
            page = paginator.paginate_queryset(
                video.comments.select_related("author", "video"), request, view=self
            )
            data = CommentSerializer(page, many=True, context=self.get_serializer_context()).data
            return paginator.get_paginated_response(data)

        serializer = CommentCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        text = serializer.validated_data["text"]
        label, score = ai.analyze_sentiment(text)
        with transaction.atomic():
            comment = Comment.objects.create(
                video=video, author=request.user, text=text, sentiment=label, sentiment_score=score
            )
            Video.objects.filter(pk=video.pk).update(comment_count=F("comment_count") + 1)
        return Response(
            CommentSerializer(comment, context=self.get_serializer_context()).data,
            status=status.HTTP_201_CREATED,
        )


class CommentDetailView(generics.DestroyAPIView):
    """DELETE /api/comments/<id>/"""

    queryset = Comment.objects.select_related("video", "author")
    permission_classes = [IsAuthenticated, IsCommentOwnerOrVideoOwner]

    def perform_destroy(self, instance):
        with transaction.atomic():
            video_id = instance.video_id
            instance.delete()
            Video.objects.filter(pk=video_id).update(comment_count=F("comment_count") - 1)
