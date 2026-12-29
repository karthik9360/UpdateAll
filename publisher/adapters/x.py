import mimetypes
import time
from datetime import timedelta
from pathlib import Path

import requests
from django.conf import settings
from django.utils import timezone
from requests.auth import HTTPBasicAuth

from .base import PlatformAdapter, PublishingError, connected_account

API_BASE = "https://api.x.com"


class XAdapter(PlatformAdapter):
    timeout = 120
    chunk_size = 4 * 1024 * 1024

    def publish(self, post):
        account = connected_account("x")
        access_token = self._access_token(account)
        media_id = None
        if post.media:
            suffix = Path(post.media.name).suffix.lower()
            if suffix not in {".mp4", ".jpg", ".jpeg", ".png"}:
                raise PublishingError("X accepts MP4 video or JPG/PNG image.")
            if suffix == ".mp4":
                media_id = self._upload_video(post.media.path, access_token)
            else:
                media_id = self._upload_image(post.media.path, access_token)

        payload = self._request(
            "POST",
            f"{API_BASE}/2/tweets",
            access_token,
            json={
                "text": self.caption_with_tags(post.description, post.tags),
                **(
                    {"media": {"media_ids": [media_id]}}
                    if media_id
                    else {}
                ),
            },
        )
        post_id = payload.get("data", {}).get("id")
        if not post_id:
            raise PublishingError("X did not return a post ID.")
        return f"https://x.com/i/status/{post_id}"

    def _access_token(self, account):
        if not account.refresh_token:
            raise PublishingError(
                "Reconnect X using OAuth 2.0. Existing OAuth 1.0a tokens cannot "
                "be used by the current X connector."
            )
        if (
            account.access_token
            and (
                account.expires_at is None
                or account.expires_at > timezone.now()
            )
        ):
            return account.access_token
        if not settings.X_CLIENT_ID:
            raise PublishingError("X_CLIENT_ID is missing from app settings.")

        data = {
            "grant_type": "refresh_token",
            "refresh_token": account.refresh_token,
        }
        auth = None
        if settings.X_CLIENT_SECRET:
            auth = HTTPBasicAuth(settings.X_CLIENT_ID, settings.X_CLIENT_SECRET)
        else:
            data["client_id"] = settings.X_CLIENT_ID
        payload = self._request(
            "POST",
            f"{API_BASE}/2/oauth2/token",
            data=data,
            auth=auth,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        if not payload.get("access_token"):
            raise PublishingError("X did not return a refreshed access token.")
        account.set_tokens(
            access_token=payload["access_token"],
            refresh_token=payload.get("refresh_token", account.refresh_token),
        )
        expires_in = payload.get("expires_in")
        account.expires_at = (
            timezone.now() + timedelta(seconds=max(int(expires_in) - 60, 0))
            if expires_in
            else None
        )
        account.save(
            update_fields=[
                "access_token_encrypted",
                "refresh_token_encrypted",
                "expires_at",
                "updated_at",
            ]
        )
        return payload["access_token"]

    def _upload_image(self, path, access_token):
        size = Path(path).stat().st_size
        if size > 5 * 1024 * 1024:
            raise PublishingError("X photos must be 5 MB or smaller.")
        media_type = mimetypes.guess_type(path)[0] or "application/octet-stream"
        try:
            with open(path, "rb") as media_file:
                payload = self._request(
                    "POST",
                    f"{API_BASE}/2/media/upload",
                    access_token,
                    data={"media_category": "tweet_image"},
                    files={"media": (Path(path).name, media_file, media_type)},
                )
        except OSError as exc:
            raise PublishingError(f"X media upload failed: {exc}") from exc
        media_id = payload.get("data", {}).get("id")
        if not media_id:
            raise PublishingError("X did not return an uploaded photo ID.")
        return str(media_id)

    def _upload_video(self, path, access_token):
        media_type = "video/mp4"
        try:
            initialized = self._request(
                "POST",
                f"{API_BASE}/2/media/upload/initialize",
                access_token,
                json={
                    "media_type": media_type,
                    "total_bytes": Path(path).stat().st_size,
                    "media_category": "tweet_video",
                },
            )
            media_id = str(initialized["data"]["id"])
            with open(path, "rb") as media_file:
                segment_index = 0
                while chunk := media_file.read(self.chunk_size):
                    self._request(
                        "POST",
                        f"{API_BASE}/2/media/upload/{media_id}/append",
                        access_token,
                        data={"segment_index": segment_index},
                        files={
                            "media": (
                                "chunk",
                                chunk,
                                "application/octet-stream",
                            )
                        },
                    )
                    segment_index += 1
            finalized = self._request(
                "POST",
                f"{API_BASE}/2/media/upload/{media_id}/finalize",
                access_token,
            )
        except (OSError, KeyError) as exc:
            raise PublishingError(f"X video upload failed: {exc}") from exc

        processing = finalized.get("data", {}).get("processing_info")
        if processing:
            self._wait_for_processing(media_id, access_token)
        return media_id

    def _wait_for_processing(self, media_id, access_token):
        deadline = time.monotonic() + 300
        while time.monotonic() < deadline:
            status = self._request(
                "GET",
                f"{API_BASE}/2/media/upload",
                access_token,
                params={"command": "STATUS", "media_id": media_id},
            )
            processing = status.get("data", {}).get("processing_info", {})
            state = processing.get("state")
            if state == "succeeded" or not state:
                return
            if state == "failed":
                error = processing.get("error", {}).get("message", "unknown error")
                raise PublishingError(f"X could not process the video: {error}")
            time.sleep(processing.get("check_after_secs", 5))
        raise PublishingError("X video processing timed out.")

    def _request(self, method, url, access_token=None, **kwargs):
        try:
            headers = kwargs.pop("headers", {})
            if access_token:
                headers["Authorization"] = f"Bearer {access_token}"
            response = requests.request(
                method,
                url,
                headers=headers,
                timeout=self.timeout,
                **kwargs,
            )
            payload = response.json() if response.content else {}
        except (requests.RequestException, ValueError) as exc:
            raise PublishingError(f"X API request failed: {exc}") from exc
        if not response.ok or payload.get("errors") or payload.get("error"):
            detail = payload.get("detail") or payload.get("title")
            if not detail:
                detail = payload.get("error_description") or payload.get("error")
            if not detail:
                errors = payload.get("errors", [])
                detail = errors[0].get("message") if errors else response.reason
            raise PublishingError(f"X API: {detail}")
        return payload
