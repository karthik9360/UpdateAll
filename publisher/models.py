from django.db import models

from .security import decrypt_secret, encrypt_secret


class ContentPost(models.Model):
    media = models.FileField(upload_to="uploads/%Y/%m/%d/", blank=True)
    description = models.TextField()
    tags = models.JSONField(default=list)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"Post {self.pk}: {self.description[:60]}"


class PlatformPublication(models.Model):
    class Platform(models.TextChoices):
        YOUTUBE = "youtube", "YouTube"
        INSTAGRAM = "instagram", "Instagram"
        X = "x", "X"
        FACEBOOK = "facebook", "Facebook"

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        UPLOADING = "uploading", "Uploading"
        SUCCEEDED = "succeeded", "Succeeded"
        FAILED = "failed", "Failed"

    post = models.ForeignKey(
        ContentPost, on_delete=models.CASCADE, related_name="publications"
    )
    platform = models.CharField(max_length=20, choices=Platform.choices)
    status = models.CharField(
        max_length=12, choices=Status.choices, default=Status.PENDING
    )
    error_message = models.TextField(blank=True)
    published_url = models.URLField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["id"]
        constraints = [
            models.UniqueConstraint(
                fields=["post", "platform"], name="unique_platform_per_post"
            )
        ]

    def __str__(self):
        return f"{self.get_platform_display()} - {self.get_status_display()}"


class ConnectedAccount(models.Model):
    platform = models.CharField(
        max_length=20,
        choices=PlatformPublication.Platform.choices,
        unique=True,
    )
    account_id = models.CharField(max_length=255, blank=True)
    account_name = models.CharField(max_length=255, blank=True)
    access_token_encrypted = models.TextField(blank=True)
    refresh_token_encrypted = models.TextField(blank=True)
    access_token_secret_encrypted = models.TextField(blank=True)
    expires_at = models.DateTimeField(null=True, blank=True)
    connected_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def set_tokens(self, access_token="", refresh_token="", access_token_secret=""):
        self.access_token_encrypted = encrypt_secret(access_token)
        self.refresh_token_encrypted = encrypt_secret(refresh_token)
        self.access_token_secret_encrypted = encrypt_secret(access_token_secret)

    @property
    def access_token(self):
        return decrypt_secret(self.access_token_encrypted)

    @property
    def refresh_token(self):
        return decrypt_secret(self.refresh_token_encrypted)

    @property
    def access_token_secret(self):
        return decrypt_secret(self.access_token_secret_encrypted)

    def __str__(self):
        return f"{self.get_platform_display()}: {self.account_name or self.account_id}"
