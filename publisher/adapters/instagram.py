import time
from pathlib import Path

import requests
from django.conf import settings

from .base import PlatformAdapter, PublishingError, connected_account


class InstagramAdapter(PlatformAdapter):
    timeout = 30

    def publish(self, post):
        if not post.media:
            raise PublishingError("Instagram requires an MP4 video or JPEG photo.")
        account = connected_account("instagram")
        if not account.access_token or not account.account_id:
            raise PublishingError("Reconnect your Instagram account.")
        self.access_token = account.access_token
        if not settings.PUBLIC_MEDIA_BASE_URL:
            raise PublishingError(
                "Set PUBLIC_MEDIA_BASE_URL to an HTTPS host that Instagram can fetch."
            )
        if not settings.PUBLIC_MEDIA_BASE_URL.startswith("https://"):
            raise PublishingError("PUBLIC_MEDIA_BASE_URL must use HTTPS.")

        base = f"https://graph.facebook.com/{settings.META_GRAPH_VERSION}"
        media_url = f"{settings.PUBLIC_MEDIA_BASE_URL}{post.media.url}"
        suffix = Path(post.media.name).suffix.lower()
        if suffix == ".mp4":
            media_data = {
                "media_type": "REELS",
                "video_url": media_url,
                "caption": self.caption_with_tags(post.description, post.tags),
            }
        elif suffix in {".jpg", ".jpeg"}:
            media_data = {
                "image_url": media_url,
                "caption": self.caption_with_tags(post.description, post.tags),
            }
        else:
            raise PublishingError(
                "Instagram accepts MP4 videos or JPEG photos; PNG is not supported."
            )

        response = self._request(
            "POST",
            f"{base}/{account.account_id}/media",
            data=media_data,
        )
        container_id = response.get("id")
        if not container_id:
            raise PublishingError("Instagram did not return a media container ID.")

        if suffix == ".mp4":
            deadline = time.monotonic() + 300
            while time.monotonic() < deadline:
                status = self._request(
                    "GET",
                    f"{base}/{container_id}",
                    params={"fields": "status_code,status"},
                )
                status_code = status.get("status_code")
                if status_code == "FINISHED":
                    break
                if status_code == "ERROR":
                    raise PublishingError(
                        f"Instagram could not process the video: {status.get('status', 'unknown error')}"
                    )
                time.sleep(5)
            else:
                raise PublishingError("Instagram video processing timed out.")

        published = self._request(
            "POST",
            f"{base}/{account.account_id}/media_publish",
            data={
                "creation_id": container_id,
            },
        )
        media_id = published.get("id")
        if not media_id:
            raise PublishingError("Instagram did not return a published media ID.")
        details = self._request(
            "GET",
            f"{base}/{media_id}",
            params={"fields": "permalink"},
        )
        return details.get("permalink", "")

    def _request(self, method, url, **kwargs):
        try:
            headers = kwargs.pop("headers", {})
            headers["Authorization"] = f"Bearer {self.access_token}"
            response = requests.request(
                method, url, timeout=self.timeout, headers=headers, **kwargs
            )
            payload = response.json()
        except (requests.RequestException, ValueError) as exc:
            raise PublishingError(f"Instagram Graph API request failed: {exc}") from exc
        if not response.ok or "error" in payload:
            error = payload.get("error", {})
            message = error.get("message", response.reason)
            raise PublishingError(f"Instagram Graph API: {message}")
        return payload
