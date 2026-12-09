from django.contrib import admin
from django.urls import include, path

from accounts.views import ProfileView

urlpatterns = [
    path("admin/", admin.site.urls),
    path("api/auth/", include("accounts.urls")),
    path("api/users/<str:username>/", ProfileView.as_view(), name="user-profile"),
    path("api/", include("videos.urls")),
]
