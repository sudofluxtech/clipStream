from django.contrib.auth import get_user_model
from django.db.models import Count, Q, Sum
from django.db.models.functions import Coalesce
from rest_framework import generics, permissions

from .serializers import MeSerializer, ProfileSerializer, RegisterSerializer

User = get_user_model()


class RegisterView(generics.CreateAPIView):
    """POST /api/auth/register/ - create an account (login is a separate JWT call)."""

    serializer_class = RegisterSerializer
    permission_classes = [permissions.AllowAny]


class MeView(generics.RetrieveUpdateAPIView):
    """GET/PATCH /api/auth/me/ - the signed-in user's own account."""

    serializer_class = MeSerializer
    permission_classes = [permissions.IsAuthenticated]
    http_method_names = ["get", "patch", "head", "options"]

    def get_object(self):
        return self.request.user


class ProfileView(generics.RetrieveAPIView):
    """GET /api/users/<username>/ - public profile with aggregate statistics."""

    serializer_class = ProfileSerializer
    permission_classes = [permissions.AllowAny]
    lookup_field = "username"

    def get_queryset(self):
        # One SQL query: counts and sums are computed by the database.
        return User.objects.filter(is_active=True).annotate(
            video_count=Count("videos", filter=Q(videos__is_flagged=False)),
            total_likes=Coalesce(Sum("videos__like_count"), 0),
        )
