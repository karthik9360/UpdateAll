# Social Publisher

A single-user Django dashboard for queueing one video or post to YouTube, Instagram, X, and a Facebook Page. Each platform gets an independent Celery job, so a failed API upload does not block the others. Platform results and errors are recorded in the upload history.

## Requirements

- Python 3.10+
- Redis (Celery broker)
- `ffprobe` from FFmpeg on `PATH` when uploading videos to YouTube, Instagram, or X (used to validate duration)
- Pillow (installed from `requirements.txt`) for validating Instagram photo dimensions
- Developer app/API access and OAuth credentials for each platform you intend to use
- A public HTTPS media host for Instagram media; Meta fetches the image/video URL from its servers

## Docker Compose

Install Docker Desktop, then from the project directory:

```powershell
Copy-Item .env.example .env
# Edit .env and set DJANGO_SECRET_KEY before deployment.
docker compose up --build
```

Compose starts Redis, the Django web app, and the Celery worker. The web service runs migrations at startup. Open `http://127.0.0.1:8000/` (use this same host for OAuth callbacks); upload history is at `/history/`. To create an admin user, run `docker compose exec web python manage.py createsuperuser`. Follow logs with `docker compose logs -f web worker`; stop services with `docker compose down`. The named database and media volumes persist across restarts. Add `-v` to `docker compose down` only if you intend to permanently delete those volumes.

The Compose setup is for local development. Instagram still requires a public HTTPS URL for uploaded media. To publish from a Docker-hosted deployment, configure a public HTTPS domain/reverse proxy that exposes the shared `/media/` files, then set `PUBLIC_MEDIA_BASE_URL` in `.env` to that HTTPS origin. `http://localhost:8000` cannot be fetched by Meta.

## Local setup

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
Copy-Item .env.example .env
```

Edit `.env`. Set a long random `DJANGO_SECRET_KEY`, the Redis URL, and the OAuth app credentials for the platforms you will use. Do not commit `.env`. In production, set `DJANGO_DEBUG=False`, configure `DJANGO_ALLOWED_HOSTS`, `OAUTH_REDIRECT_BASE_URL` and registered HTTPS callback URLs, and serve uploaded media from private or appropriately protected storage.

Apply migrations and create an optional Django admin account:

```powershell
python manage.py migrate
python manage.py createsuperuser
```

Start Redis, then run the web server and worker in separate terminals:

```powershell
python manage.py runserver
celery -A config worker --loglevel=info --pool=solo
```

`--pool=solo` is suitable for local development on Windows. Use a production-supported worker pool and process manager when deploying.

Run tests with:

```powershell
python manage.py test publisher
```

## Connect platform accounts

The app uses each provider's official OAuth authorization page; it never asks you to enter your social-media password into this app. Set the OAuth app's client ID/secret in `.env`, register the callback URLs below with the provider, start the app, then visit `/accounts/` and connect each platform. For local use, open the app with the same hostname as `OAUTH_REDIRECT_BASE_URL` (default `http://127.0.0.1:8000`) so the authorization session cookie reaches the callback. OAuth tokens are encrypted in the database using `DJANGO_SECRET_KEY`; keep that key stable and private.

Authorization is saved between uploads. Providers can still revoke tokens, require renewed consent, or expire access; if that happens, disconnect/reconnect the account. The application itself has no login layer, so keep it private and do not expose it to untrusted users.

### YouTube

1. Create a Google Cloud project, enable **YouTube Data API v3**, and configure an OAuth consent screen.
2. Create a Google OAuth **Web application** client. Add exactly `http://127.0.0.1:8000/oauth/youtube/callback/` as an authorized redirect URI for local development (or the exact corresponding HTTPS URL for deployment). Scheme, hostname, port, path, and trailing slash must match. The Accounts page shows the exact callback URL configured in this app.
3. Set `YOUTUBE_CLIENT_ID` and `YOUTUBE_CLIENT_SECRET` in `.env`. Then connect YouTube in `/accounts/` and grant the `youtube.upload` and `youtube.readonly` permissions. The app uses the read-only scope to show the channel name and ID in Connected accounts, and stores the refresh token to refresh access during publishing.
4. Set `YOUTUBE_PRIVACY_STATUS` to `private`, `unlisted`, or `public` (default: `public`). Unverified API projects may have upload restrictions.

### Instagram and Facebook

1. Use an Instagram professional account connected to a Facebook Page if you want to publish to Instagram.
2. Create a Meta developer app and add the Facebook Login and Graph API products. Register `http://127.0.0.1:8000/oauth/meta/callback/` as a valid OAuth redirect URI.
3. Set `META_APP_ID` and `META_APP_SECRET` in `.env`. Complete any Meta app review/business verification required for the publishing permissions.
4. Open `/accounts/`, connect Facebook and/or Instagram, sign in at Meta, grant the requested permissions, and select the Page/account to publish to. Instagram typically needs `pages_show_list`, `pages_read_engagement`, `instagram_basic`, and `instagram_content_publish`; Facebook Page publishing typically needs `pages_show_list`, `pages_read_engagement`, and `pages_manage_posts`. Meta may change permission requirements.
5. Configure a public HTTPS origin in `PUBLIC_MEDIA_BASE_URL` (for example `https://media.example.com`). Instagram fetches media from this URL, so localhost is not sufficient.
6. Instagram supports MP4 Reels and single-photo JPEG posts; the photo size/dimension/aspect checks and current API restrictions are described below. Facebook Pages support text, image, and video posts; personal-profile publishing is not supported.

### X

1. In the X Developer Portal, enable **OAuth 2.0** user authentication and choose a **Web App** client for a server-side app secret. Set app permissions to read/write and include media upload access.
2. Register `http://127.0.0.1:8000/oauth/x/callback/` as the app's callback/redirect URI and set the app's OAuth 2.0 **Client ID** in `X_CLIENT_ID`. Set its **Client Secret** in `X_CLIENT_SECRET` if your app is a confidential Web App. The old Consumer Key/Secret and app-only Bearer Token are not used by this OAuth 2.0 flow.
3. Connect X in `/accounts/`. The app uses PKCE and requests `tweet.read`, `tweet.write`, `users.read`, `media`, and `offline.access`, then stores encrypted access/refresh tokens and refreshes access automatically. X access depends on your current API plan and endpoint entitlements.
4. X's current documented default video limit is 20 minutes / 512 MB; the upload form checks this duration. Media and post limits are enforced again by X and vary with user entitlements. API errors appear in the per-platform upload status.

## First test upload

1. Start Redis, the Django server, and the Celery worker.
2. Set up developer apps and connect each intended platform once from `http://127.0.0.1:8000/accounts/`.
3. Begin with a short MP4 and one connected platform. For Instagram, first verify that the public media URL is reachable over HTTPS.
4. Open `http://127.0.0.1:8000/`, select the video or photo and platform, enter a description and comma-separated tags, then queue publishing.
5. Open the upload detail/history page to check each platform's pending, uploading, succeeded, or failed result and any published link/error. Confirm publication and visibility in the provider's own UI before using `public` posting for real content.

## Content and validation

- Uploads accept MP4, JPG, and PNG, up to 512 MB. YouTube requires MP4; Instagram accepts MP4 Reels and eligible JPEG photo posts; X/Facebook support text-only, image, and video posts.
- Tags are stored as a normalized list. YouTube receives tag strings in its `snippet.tags`; Instagram, X, and Facebook receive `#hashtags` in the caption/message.
- The app enforces format, size, platform/media compatibility, Instagram photo dimensions, and the documented 12-hour YouTube, 15-minute Instagram Reels, and 20-minute default X duration limits locally using `ffprobe`. X photos must be 5 MB or smaller. Provider encoding, account, and plan restrictions can vary and are also enforced by the provider APIs; review the current platform documentation before uploading. Instagram also needs externally hosted media, as described above.
- This is a single-user tool and intentionally has no account/login layer. Do not expose it publicly without adding authentication, authorization, secure media storage, and production deployment hardening.
#   U p d a t e A l l  
 