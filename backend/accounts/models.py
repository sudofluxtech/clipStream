from django.contrib.auth.models import AbstractUser
from django.db import models


class User(AbstractUser):
    """Custom user model (defined from day one so it can be extended safely later)."""

    email = models.EmailField("email address", unique=True)
    bio = models.CharField(max_length=300, blank=True)

    def __str__(self) -> str:
        return self.username
