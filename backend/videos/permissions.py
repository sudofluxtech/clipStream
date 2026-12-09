from rest_framework.permissions import SAFE_METHODS, BasePermission


class IsOwnerOrReadOnly(BasePermission):
    """Anyone may read; only the video's author may edit or delete it."""

    def has_object_permission(self, request, view, obj):
        return request.method in SAFE_METHODS or obj.author_id == request.user.id


class IsCommentOwnerOrVideoOwner(BasePermission):
    """A comment can be deleted by its author or by the owner of the video."""

    def has_object_permission(self, request, view, obj):
        return request.user.id in (obj.author_id, obj.video.author_id)
