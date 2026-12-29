import base64
import hashlib
from datetime import timedelta
from io import BytesIO
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlparse

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.utils import timezone
from PIL import Image

from .adapters.base import PlatformAdapter, PublishingError
from .adapters.facebook import FacebookAdapter
from .adapters.instagram import InstagramAdapter
from .adapters.x import XAdapter
from .adapters.youtube import YouTubeAdapter
from .forms import PublishForm
from .models import ConnectedAccount, ContentPost, PlatformPublication
from .tasks import publish_to_platform


class PublishFormTests(TestCase):
    def test_youtube_rejects_image_and_instagram_rejects_png(self):
        form = PublishForm(
            data={
                "platforms": ["youtube"],
                "description": "A test post",
                "tags": "",
            },
            files={
                "media": SimpleUploadedFile("photo.jpg", b"image", "image/jpeg")
            },
        )
        self.assertFalse(form.is_valid())
        self.assertIn("media", form.errors)

        png = BytesIO()
        Image.new("RGB", (640, 640)).save(png, format="PNG")
        form = PublishForm(
            data={
                "platforms": ["instagram"],
                "description": "A test photo",
                "tags": "",
            },
            files={
                "media": SimpleUploadedFile("photo.png", png.getvalue(), "image/png")
            },
        )
        self.assertFalse(form.is_valid())
        self.assertIn("JPEG", str(form.errors))

    def test_instagram_accepts_eligible_jpeg_photo(self):
        jpeg = BytesIO()
        Image.new("RGB", (640, 640)).save(jpeg, format="JPEG")
        form = PublishForm(
            data={
                "platforms": ["instagram"],
                "description": "A test photo",
                "tags": "",
            },
            files={
                "media": SimpleUploadedFile("photo.jpg", jpeg.getvalue(), "image/jpeg")
            },
        )
        self.assertTrue(form.is_valid(), form.errors)

    def test_instagram_requires_media(self):
        form = PublishForm(
            data={
                "platforms": ["instagram"],
                "description": "A text-only post",
                "tags": "",
            }
        )
        self.assertFalse(form.is_valid())
        self.assertIn("media", form.errors)

    def test_accepts_mp4_and_normalizes_comma_separated_tags(self):
        with patch("publisher.forms.probe_video_duration", return_value=15):
            form = PublishForm(
                data={
                    "platforms": ["youtube"],
                    "description": "A test video",
                    "tags": " #travel, food, travel ,, #weekend ",
                },
                files={"media": SimpleUploadedFile("clip.mp4", b"video", "video/mp4")},
            )
            self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["tags"], ["travel", "food", "weekend"])

    @patch("publisher.forms.probe_video_duration", return_value=20 * 60 + 1)
    def test_rejects_video_over_x_duration_limit(self, _probe):
        form = PublishForm(
            data={
                "platforms": ["x"],
                "description": "A test video",
                "tags": "",
            },
            files={"media": SimpleUploadedFile("clip.mp4", b"video", "video/mp4")},
        )
        self.assertFalse(form.is_valid())
        self.assertIn("20 minutes", str(form.errors))

    def test_text_only_is_supported_for_facebook_and_x(self):
        form = PublishForm(
            data={
                "platforms": ["facebook", "x"],
                "description": "Text post",
                "tags": "",
            }
        )
        self.assertTrue(form.is_valid(), form.errors)


class AccountConnectionTests(TestCase):
    def test_accounts_page_shows_connected_profile_details(self):
        ConnectedAccount.objects.create(
            platform="x",
            account_id="x-user-id",
            account_name="myhandle",
        )

        response = self.client.get("/accounts/")

        self.assertContains(response, "Profile")
        self.assertContains(response, "Account ID")
        self.assertContains(response, "x-user-id")
        self.assertContains(response, 'href="https://x.com/myhandle"')

    @patch("publisher.oauth_views.Flow")
    @override_settings(
        YOUTUBE_CLIENT_ID="client-id",
        YOUTUBE_CLIENT_SECRET="client-secret",
        OAUTH_REDIRECT_BASE_URL="http://testserver",
    )
    def test_youtube_connect_redirects_to_google_login(self, flow_class):
        flow = flow_class.from_client_config.return_value
        flow.code_verifier = "test-code-verifier"
        flow.authorization_url.return_value = (
            "https://accounts.google.com/o/oauth2/auth?state=google-state",
            "google-state",
        )
        response = self.client.get("/accounts/connect/youtube/")
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response["Location"].startswith("https://accounts.google.com/"))
        self.assertEqual(
            self.client.session["youtube_oauth_code_verifier"],
            "test-code-verifier",
        )
        scopes = flow_class.from_client_config.call_args.kwargs["scopes"]
        self.assertIn("https://www.googleapis.com/auth/youtube.upload", scopes)
        self.assertIn("https://www.googleapis.com/auth/youtube.readonly", scopes)

    @override_settings(
        META_APP_ID="meta-id",
        META_APP_SECRET="meta-secret",
        META_GRAPH_VERSION="v22.0",
        OAUTH_REDIRECT_BASE_URL="http://testserver",
    )
    def test_instagram_connect_redirects_to_meta_login(self):
        response = self.client.get("/accounts/connect/instagram/")
        self.assertEqual(response.status_code, 302)
        parsed_url = urlparse(response["Location"])
        self.assertEqual(parsed_url.netloc, "www.facebook.com")
        query = parse_qs(parsed_url.query)
        self.assertEqual(query["client_id"], ["meta-id"])
        self.assertIn("instagram_content_publish", query["scope"][0])

    @override_settings(
        X_CLIENT_ID="x-client-id",
        X_CLIENT_SECRET="x-client-secret",
        OAUTH_REDIRECT_BASE_URL="http://testserver",
    )
    def test_x_connect_uses_oauth2_pkce(self):
        response = self.client.get("/accounts/connect/x/")
        self.assertEqual(response.status_code, 302)
        parsed_url = urlparse(response["Location"])
        self.assertEqual(parsed_url.netloc, "x.com")
        query = parse_qs(parsed_url.query)
        self.assertEqual(query["client_id"], ["x-client-id"])
        self.assertEqual(query["redirect_uri"], ["http://testserver/oauth/x/callback/"])
        self.assertEqual(query["code_challenge_method"], ["S256"])
        self.assertIn("tweet.write", query["scope"][0])
        self.assertIn("offline.access", query["scope"][0])
        verifier = self.client.session["x_oauth2"]["verifier"]
        expected_challenge = base64.urlsafe_b64encode(
            hashlib.sha256(verifier.encode("ascii")).digest()
        ).decode("ascii").rstrip("=")
        self.assertEqual(query["code_challenge"], [expected_challenge])

    @patch("publisher.oauth_views.requests.get")
    @patch("publisher.oauth_views._exchange_x_code")
    @override_settings(
        X_CLIENT_ID="x-client-id",
        OAUTH_REDIRECT_BASE_URL="http://testserver",
    )
    def test_x_oauth2_callback_saves_user_and_refresh_tokens(
        self, exchange_code, get_user
    ):
        exchange_code.return_value = {
            "access_token": "access-token",
            "refresh_token": "refresh-token",
            "expires_in": 7200,
        }
        get_user.return_value = Mock(
            status_code=200,
            json=lambda: {"data": {"id": "x-user-id", "username": "myhandle"}},
        )
        session = self.client.session
        session["x_oauth2"] = {"state": "valid-state", "verifier": "pkce-verifier"}
        session.save()

        response = self.client.get(
            "/oauth/x/callback/?state=valid-state&code=auth-code"
        )
        self.assertRedirects(response, "/accounts/")
        exchange_code.assert_called_once_with(
            code="auth-code",
            verifier="pkce-verifier",
            callback="http://testserver/oauth/x/callback/",
        )
        account = ConnectedAccount.objects.get(platform="x")
        self.assertEqual(account.account_id, "x-user-id")
        self.assertEqual(account.account_name, "myhandle")
        self.assertEqual(account.access_token, "access-token")
        self.assertEqual(account.refresh_token, "refresh-token")
        self.assertIsNotNone(account.expires_at)

    @patch("publisher.oauth_views.requests.post")
    @override_settings(X_CLIENT_ID="x-client-id", X_CLIENT_SECRET="x-client-secret")
    def test_x_token_exchange_uses_pkce_and_confidential_client_auth(self, post):
        from .oauth_views import _exchange_x_code

        post.return_value = Mock(
            ok=True,
            content=b'{"access_token":"access-token"}',
            json=lambda: {"access_token": "access-token"},
        )
        token = _exchange_x_code(
            "auth-code", "verifier-value", "http://testserver/oauth/x/callback/"
        )
        self.assertEqual(token["access_token"], "access-token")
        kwargs = post.call_args.kwargs
        self.assertEqual(kwargs["data"]["code_verifier"], "verifier-value")
        self.assertEqual(kwargs["data"]["redirect_uri"], "http://testserver/oauth/x/callback/")
        self.assertNotIn("client_id", kwargs["data"])
        self.assertIsNotNone(kwargs["auth"])

    @override_settings(
        OAUTH_REDIRECT_BASE_URL="http://127.0.0.1:8000",
        YOUTUBE_CLIENT_ID="google-id",
        YOUTUBE_CLIENT_SECRET="google-secret",
        X_CLIENT_ID="x-client-id",
    )
    def test_accounts_page_shows_exact_provider_callback_urls(self):
        response = self.client.get("/accounts/")
        self.assertContains(
            response, "http://127.0.0.1:8000/oauth/youtube/callback/"
        )
        self.assertContains(response, "http://127.0.0.1:8000/oauth/x/callback/")

    def test_oauth_tokens_are_encrypted_at_rest(self):
        account = ConnectedAccount.objects.create(platform="x")
        account.set_tokens(
            access_token="private-access-token",
            refresh_token="private-refresh-token",
            access_token_secret="private-access-secret",
        )
        account.save()
        account.refresh_from_db()
        self.assertNotIn("private-access-token", account.access_token_encrypted)
        self.assertEqual(account.access_token, "private-access-token")
        self.assertEqual(account.refresh_token, "private-refresh-token")
        self.assertEqual(account.access_token_secret, "private-access-secret")

    def test_upload_requires_selected_platform_to_be_connected(self):
        response = self.client.post(
            "/",
            {
                "platforms": ["facebook"],
                "description": "A text post",
                "tags": "",
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Connect these accounts before publishing")
        self.assertFalse(ContentPost.objects.exists())

    @override_settings(
        YOUTUBE_CLIENT_ID="google-id",
        YOUTUBE_CLIENT_SECRET="google-secret",
        META_APP_ID="meta-id",
        META_APP_SECRET="meta-secret",
        X_CLIENT_ID="x-client-id",
    )
    def test_account_links_open_provider_in_new_tab(self):
        response = self.client.get("/accounts/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'target="_blank" rel="noopener"')

    @override_settings(
        YOUTUBE_CLIENT_ID="",
        YOUTUBE_CLIENT_SECRET="",
        META_APP_ID="",
        META_APP_SECRET="",
        X_CLIENT_ID="",
    )
    def test_account_page_explains_missing_provider_credentials(self):
        response = self.client.get("/accounts/")
        self.assertContains(response, "Setup required")
        self.assertContains(response, "META_APP_ID and META_APP_SECRET")
        self.assertContains(response, "X_CLIENT_ID")

    @patch("publisher.views.publish_to_platform.delay")
    def test_connected_platform_can_be_queued(self, queue_task):
        ConnectedAccount.objects.create(platform="facebook")
        response = self.client.post(
            "/",
            {
                "platforms": ["facebook"],
                "description": "A text post",
                "tags": "",
            },
        )
        publication = PlatformPublication.objects.get()
        self.assertRedirects(response, f"/posts/{publication.post_id}/")
        queue_task.assert_called_once_with(publication.pk)

    def test_oauth_callback_rejects_state_mismatch(self):
        response = self.client.get(
            "/oauth/youtube/callback/?state=wrong&code=not-a-real-code"
        )
        self.assertRedirects(response, "/accounts/")
        self.assertFalse(ConnectedAccount.objects.exists())

    @patch("publisher.oauth_views.build")
    @patch("publisher.oauth_views.Flow")
    @override_settings(
        YOUTUBE_CLIENT_ID="client-id",
        YOUTUBE_CLIENT_SECRET="client-secret",
        OAUTH_REDIRECT_BASE_URL="http://testserver",
    )
    def test_youtube_oauth_callback_persists_channel_profile(
        self, flow_class, build_youtube
    ):
        credentials = type(
            "Credentials",
            (),
            {"token": "access-token", "refresh_token": "refresh-token"},
        )()
        flow_class.from_client_config.return_value.credentials = credentials
        build_youtube.return_value.channels.return_value.list.return_value.execute.return_value = {
            "items": [
                {
                    "id": "youtube-channel-id",
                    "snippet": {"title": "My YouTube Channel"},
                }
            ]
        }
        session = self.client.session
        session["youtube_oauth_state"] = "valid-state"
        session["youtube_oauth_code_verifier"] = "verifier-value"
        session.save()

        response = self.client.get(
            "/oauth/youtube/callback/?state=valid-state&code=auth-code"
        )
        self.assertRedirects(response, "/accounts/")
        account = ConnectedAccount.objects.get(platform="youtube")
        self.assertEqual(account.account_id, "youtube-channel-id")
        self.assertEqual(account.account_name, "My YouTube Channel")
        self.assertEqual(account.refresh_token, "refresh-token")
        self.assertNotIn("refresh-token", account.refresh_token_encrypted)
        flow_class.from_client_config.assert_called_once()
        self.assertEqual(
            flow_class.from_client_config.call_args.kwargs["code_verifier"],
            "verifier-value",
        )
        build_youtube.assert_called_once_with(
            "youtube", "v3", credentials=credentials, cache_discovery=False
        )

    @patch("publisher.oauth_views._meta_request")
    @patch("publisher.oauth_views._meta_access_token", return_value="user-token")
    @override_settings(
        META_APP_ID="meta-id",
        META_APP_SECRET="meta-secret",
        META_GRAPH_VERSION="v22.0",
        OAUTH_REDIRECT_BASE_URL="http://testserver",
    )
    def test_meta_callback_selects_and_persists_page_token(
        self, _access_token, meta_request
    ):
        meta_request.return_value = {
            "data": [
                {
                    "id": "page-id",
                    "name": "My Page",
                    "access_token": "page-access-token",
                }
            ]
        }
        session = self.client.session
        session["meta_oauth"] = {"state": "valid-state", "platform": "facebook"}
        session.save()

        response = self.client.get(
            "/oauth/meta/callback/?state=valid-state&code=auth-code"
        )
        self.assertRedirects(response, "/accounts/select-meta/")
        response = self.client.post(
            "/accounts/select-meta/", {"page_id": "page-id"}
        )
        self.assertRedirects(response, "/accounts/")
        account = ConnectedAccount.objects.get(platform="facebook")
        self.assertEqual(account.account_id, "page-id")
        self.assertEqual(account.access_token, "page-access-token")
        self.assertNotIn("page-access-token", account.access_token_encrypted)


class TagFormattingTests(TestCase):
    def test_formats_platform_hashtags_without_whitespace(self):
        self.assertEqual(
            PlatformAdapter.caption_with_tags(
                "A caption", ["summer trip", "food"]
            ),
            "A caption\n\n#summertrip #food",
        )


class AdapterTests(TestCase):
    def make_post(self, media=None):
        post = ContentPost.objects.create(
            media=media, description="A caption", tags=["travel", "sunset"]
        )
        return post

    def connect(self, platform, access_token="token", refresh_token="", secret=""):
        account = ConnectedAccount.objects.create(
            platform=platform, account_id=f"{platform}-id", account_name="My account"
        )
        account.set_tokens(
            access_token=access_token,
            refresh_token=refresh_token,
            access_token_secret=secret,
        )
        account.save()
        return account

    @patch("publisher.adapters.youtube.build")
    @patch("publisher.adapters.youtube.Credentials")
    @patch("publisher.adapters.youtube.MediaFileUpload")
    @override_settings(
        YOUTUBE_CLIENT_ID="id",
        YOUTUBE_CLIENT_SECRET="secret",
    )
    def test_youtube_adapter_returns_video_link(
        self, media_upload, credentials, build
    ):
        self.connect("youtube", refresh_token="refresh")
        credentials.return_value.refresh = Mock()
        request = Mock()
        request.execute.return_value = {"id": "abc123"}
        build.return_value.videos.return_value.insert.return_value = request
        post = self.make_post(media="clip.mp4")
        self.assertEqual(
            YouTubeAdapter().publish(post),
            "https://www.youtube.com/watch?v=abc123",
        )

    @patch("publisher.adapters.instagram.requests.request")
    @override_settings(
        PUBLIC_MEDIA_BASE_URL="https://media.example.test",
        META_GRAPH_VERSION="v22.0",
    )
    def test_instagram_adapter_creates_and_publishes_reel(self, request):
        self.connect("instagram")
        request.side_effect = [
            Mock(ok=True, json=lambda: {"id": "container"}),
            Mock(ok=True, json=lambda: {"status_code": "FINISHED"}),
            Mock(ok=True, json=lambda: {"id": "published"}),
            Mock(ok=True, json=lambda: {"permalink": "https://instagram.test/p/one"}),
        ]
        post = self.make_post(media="clip.mp4")
        self.assertEqual(
            InstagramAdapter().publish(post), "https://instagram.test/p/one"
        )

    @patch("publisher.adapters.instagram.requests.request")
    @override_settings(
        PUBLIC_MEDIA_BASE_URL="https://media.example.test",
        META_GRAPH_VERSION="v22.0",
    )
    def test_instagram_adapter_publishes_jpeg_photo(self, request):
        self.connect("instagram")
        request.side_effect = [
            Mock(ok=True, json=lambda: {"id": "container"}),
            Mock(ok=True, json=lambda: {"id": "published"}),
            Mock(ok=True, json=lambda: {"permalink": "https://instagram.test/p/photo"}),
        ]
        post = self.make_post(media="photo.jpg")
        self.assertEqual(
            InstagramAdapter().publish(post), "https://instagram.test/p/photo"
        )
        creation_call = request.call_args_list[0]
        self.assertIn("image_url", creation_call.kwargs["data"])
        self.assertNotIn("video_url", creation_call.kwargs["data"])

    @patch("publisher.adapters.facebook.requests.request")
    @override_settings(
        META_GRAPH_VERSION="v22.0",
    )
    def test_facebook_adapter_publishes_text_post(self, request):
        self.connect("facebook")
        request.return_value = Mock(
            ok=True, content=b'{"id":"page_123"}', json=lambda: {"id": "page_123"}
        )
        post = self.make_post()
        self.assertEqual(
            FacebookAdapter().publish(post), "https://www.facebook.com/page_123"
        )

    @patch("publisher.adapters.x.requests.request")
    @override_settings(
        X_CLIENT_ID="client-id",
    )
    def test_x_adapter_publishes_text_post(self, request):
        self.connect("x", refresh_token="refresh-token")
        request.return_value = Mock(
            ok=True,
            content=b'{"data":{"id":"tweet123"}}',
            json=lambda: {"data": {"id": "tweet123"}},
        )
        post = self.make_post()
        self.assertEqual(XAdapter().publish(post), "https://x.com/i/status/tweet123")
        request.assert_called_once()
        self.assertEqual(
            request.call_args.kwargs["headers"]["Authorization"],
            "Bearer token",
        )

    @patch("publisher.adapters.x.requests.request")
    @override_settings(X_CLIENT_ID="client-id")
    def test_x_adapter_refreshes_expired_access_token(self, request):
        account = self.connect("x", refresh_token="old-refresh")
        account.expires_at = timezone.now() - timedelta(seconds=1)
        account.save(update_fields=["expires_at"])
        request.return_value = Mock(
            ok=True,
            content=b'{"access_token":"new-access","refresh_token":"new-refresh","expires_in":7200}',
            json=lambda: {
                "access_token": "new-access",
                "refresh_token": "new-refresh",
                "expires_in": 7200,
            },
        )

        refreshed = XAdapter()._access_token(account)

        account.refresh_from_db()
        self.assertEqual(refreshed, "new-access")
        self.assertEqual(account.access_token, "new-access")
        self.assertEqual(account.refresh_token, "new-refresh")

    @patch("publisher.tasks.publish")
    def test_task_failure_is_recorded_without_raising(self, publish_mock):
        publish_mock.side_effect = PublishingError("API rejected the upload")
        post = self.make_post()
        publication = PlatformPublication.objects.create(
            post=post, platform=PlatformPublication.Platform.FACEBOOK
        )
        self.assertEqual(publish_to_platform(publication.pk), "failed")
        publication.refresh_from_db()
        self.assertEqual(publication.error_message, "API rejected the upload")
