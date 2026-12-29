from django.conf import settings
from google.auth.exceptions import GoogleAuthError
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from googleapiclient.http import MediaFileUpload

from .base import PlatformAdapter, PublishingError, connected_account


class YouTubeAdapter(PlatformAdapter):
    def publish(self, post):
        if not post.media:
            raise PublishingError("YouTube requires an MP4 video.")
        account = connected_account("youtube")
        required = (settings.YOUTUBE_CLIENT_ID, settings.YOUTUBE_CLIENT_SECRET)
        if not all(required):
            raise PublishingError("YouTube OAuth app settings are incomplete.")
        if not account.refresh_token:
            raise PublishingError("Reconnect your YouTube account to refresh access.")

        try:
            credentials = Credentials(
                token=None,
                refresh_token=account.refresh_token,
                token_uri="https://oauth2.googleapis.com/token",
                client_id=settings.YOUTUBE_CLIENT_ID,
                client_secret=settings.YOUTUBE_CLIENT_SECRET,
                scopes=[
                    "https://www.googleapis.com/auth/youtube.upload",
                    "https://www.googleapis.com/auth/youtube.readonly",
                ],
            )
            credentials.refresh(Request())
            youtube = build("youtube", "v3", credentials=credentials, cache_discovery=False)
            title = post.description.strip().splitlines()[0][:100] or "New video"
            request = youtube.videos().insert(
                part="snippet,status",
                body={
                    "snippet": {
                        "title": title,
                        "description": self.caption_with_tags(post.description, post.tags),
                        "tags": post.tags,
                        "categoryId": "22",
                    },
                    "status": {"privacyStatus": settings.YOUTUBE_PRIVACY_STATUS},
                },
                media_body=MediaFileUpload(
                    post.media.path, mimetype="video/mp4", resumable=True
                ),
            )
            response = request.execute()
        except (GoogleAuthError, HttpError, OSError) as exc:
            detail = getattr(exc, "reason", None) or str(exc)
            raise PublishingError(f"YouTube upload failed: {detail}") from exc

        video_id = response.get("id")
        if not video_id:
            raise PublishingError("YouTube did not return a video ID.")
        return f"https://www.youtube.com/watch?v={video_id}"
