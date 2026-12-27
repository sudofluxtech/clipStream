"""Request and response models. FastAPI validates against them and generates /api/docs from them."""
from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints, field_validator

Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
Description = Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)]


class EmailField(BaseModel):
    @field_validator("email", check_fields=False)
    @classmethod
    def valid_email(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip().lower()
        name, _, domain = value.partition("@")
        if not name or "." not in domain or "@" in domain or any(c.isspace() for c in value):
            raise ValueError("Enter a valid email address.")
        return value


class RegisterIn(EmailField):
    username: str = Field(pattern=r"^[A-Za-z0-9_.-]{3,30}$")
    email: str = Field(max_length=254)
    password: str = Field(min_length=8, max_length=128)


class LoginIn(BaseModel):
    username: str = Field(min_length=1, max_length=150)
    password: str = Field(min_length=1, max_length=128)


class RefreshIn(BaseModel):
    refresh: str


class MePatch(EmailField):
    email: str | None = Field(default=None, max_length=254)
    bio: str | None = Field(default=None, max_length=300)


class MeOut(BaseModel):
    id: str
    username: str
    email: str
    bio: str
    date_joined: str


class ProfileOut(BaseModel):
    username: str
    bio: str
    date_joined: str
    video_count: int
    total_likes: int


class TokensOut(BaseModel):
    access: str
    refresh: str


class AccessOut(BaseModel):
    access: str


class UploadIn(BaseModel):
    filename: str = Field(max_length=255)
    content_type: Literal["video/mp4", "video/webm", "video/quicktime"]
    size_bytes: int = Field(ge=1)


class VideoIn(BaseModel):
    title: Title
    description: Description = ""
    blob_name: str = Field(max_length=300)


class VideoPatch(BaseModel):
    title: Title | None = None
    description: Description | None = None


class VideoOut(BaseModel):
    id: str
    author: str
    title: str
    description: str
    video_url: str
    thumbnail_url: str | None
    content_type: str
    duration_seconds: float | None
    status: Literal["processing", "ready", "failed"]
    processing_error: str
    tags: list[str]
    ai_caption: str
    is_flagged: bool
    like_count: int
    comment_count: int
    liked_by_me: bool
    is_owner: bool
    created_at: str


class VideoPage(BaseModel):
    next: str | None
    results: list[VideoOut]


class LikeOut(BaseModel):
    liked: bool
    like_count: int


class CommentIn(BaseModel):
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]


class CommentOut(BaseModel):
    id: str
    author: str
    text: str
    sentiment: str
    sentiment_score: float | None
    created_at: str
    can_delete: bool


class CommentPage(BaseModel):
    next: str | None
    results: list[CommentOut]
