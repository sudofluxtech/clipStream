from django.contrib import admin

from .models import Comment, Like, Video


@admin.register(Video)
class VideoAdmin(admin.ModelAdmin):
    list_display = ("id", "title", "author", "is_flagged", "like_count", "comment_count", "created_at")
    list_filter = ("is_flagged",)
    search_fields = ("title", "author__username")


@admin.register(Comment)
class CommentAdmin(admin.ModelAdmin):
    list_display = ("id", "video", "author", "sentiment", "sentiment_score", "created_at")
    list_filter = ("sentiment",)


@admin.register(Like)
class LikeAdmin(admin.ModelAdmin):
    list_display = ("id", "video", "user", "created_at")
