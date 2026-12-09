from django.urls import path
from rest_framework.routers import DefaultRouter

from .views import CommentDetailView, UploadUrlView, VideoViewSet

router = DefaultRouter()
router.register("videos", VideoViewSet, basename="video")

urlpatterns = [
    # Must come before the router so "upload-url" is not treated as a video id.
    path("videos/upload-url/", UploadUrlView.as_view(), name="video-upload-url"),
    path("comments/<int:pk>/", CommentDetailView.as_view(), name="comment-detail"),
    *router.urls,
]
