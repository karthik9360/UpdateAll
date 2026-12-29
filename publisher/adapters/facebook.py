from pathlib import Path

import requests
from django.conf import settings

from .base import PlatformAdapter, PublishingError, connected_account


class FacebookAdapter(PlatformAdapter):
    timeout = 120

    def publish(self, post):
        account = connected_account("facebook")
        if not account.access_token or not account.account_id:
            raise PublishingError("Reconnect your Facebook Page.")
        self.access_token = account.access_token

        base = f"https://graph.facebook.com/{settings.META_GRAPH_VERSION}"
        message = self.caption_with_tags(post.description, post.tags)
        if not post.media:
            endpoint = f"{base}/{account.account_id}/feed"
            payload = self._request(
                "POST",
                endpoint,
                data={
                    "message": message,
                },
            )
        else:
            suffix = Path(post.media.name).suffix.lower()
            if suffix not in {".mp4", ".jpg", ".jpeg", ".png"}:
                raise PublishingError("Facebook accepts MP4 video or JPG/PNG image.")
            is_image = suffix in {".jpg", ".jpeg", ".png"}
            endpoint = f"{base}/{account.account_id}/{'photos' if is_image else 'videos'}"
            field_name = "source"
            try:
                with open(post.media.path, "rb") as media_file:
                    payload = self._request(
                        "POST",
                        endpoint,
                        data={
                            ("caption" if is_image else "description"): message,
                        },
                        files={field_name: (Path(post.media.name).name, media_file)},
                    )
            except OSError as exc:
                raise PublishingError(f"Could not read the uploaded file: {exc}") from exc

        post_id = payload.get("post_id") or payload.get("id")
        if not post_id:
            raise PublishingError("Facebook did not return a published post ID.")
        return f"https://www.facebook.com/{post_id}"

    def _request(self, method, url, **kwargs):
        try:
            headers = kwargs.pop("headers", {})
            headers["Authorization"] = f"Bearer {self.access_token}"
            response = requests.request(
                method, url, timeout=self.timeout, headers=headers, **kwargs
            )
            payload = response.json()
        except (requests.RequestException, ValueError) as exc:
            raise PublishingError(f"Facebook Graph API request failed: {exc}") from exc
        if not response.ok or "error" in payload:
            error = payload.get("error", {})
            message = error.get("message", response.reason)
            raise PublishingError(f"Facebook Graph API: {message}")
        return payload
