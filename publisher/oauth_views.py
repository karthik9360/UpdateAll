import base64
import hashlib
import secrets
from datetime import timedelta
from urllib.parse import quote, urlencode

import requests
from google.auth.exceptions import GoogleAuthError
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from django.conf import settings
from django.contrib import messages
from django.shortcuts import redirect, render
from django.utils import timezone
from django.urls import reverse
from django.views.decorators.http import require_GET, require_http_methods, require_POST
from google_auth_oauthlib.flow import Flow
from oauthlib.oauth2.rfc6749.errors import OAuth2Error
from requests.auth import HTTPBasicAuth

from .models import ConnectedAccount, PlatformPublication
from .security import decrypt_secret, encrypt_secret

YOUTUBE_SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube.readonly",
]
META_SCOPES = {
    "instagram": (
        "pages_show_list",
        "pages_read_engagement",
        "instagram_basic",
        "instagram_content_publish",
    ),
    "facebook": (
        "pages_show_list",
        "pages_read_engagement",
        "pages_manage_posts",
    ),
}
X_AUTHORIZE_URL = "https://x.com/i/oauth2/authorize"
X_TOKEN_URL = "https://api.x.com/2/oauth2/token"
X_USER_URL = "https://api.x.com/2/users/me"
X_SCOPES = "tweet.read tweet.write users.read media offline.access"


def _callback_url(route_name):
    return f"{settings.OAUTH_REDIRECT_BASE_URL}{reverse(route_name)}"


def _account_profile_url(platform, account):
    if platform == "youtube" and account.account_id:
        return f"https://www.youtube.com/channel/{quote(account.account_id, safe='')}"
    if platform == "instagram" and account.account_name:
        username = account.account_name.lstrip("@")
        return f"https://www.instagram.com/{quote(username, safe='')}/"
    if platform == "x" and account.account_name:
        username = account.account_name.lstrip("@")
        return f"https://x.com/{quote(username, safe='')}"
    if platform == "facebook" and account.account_id:
        return f"https://www.facebook.com/{quote(account.account_id, safe='')}"
    return ""


def _save_account(
    platform,
    account_id,
    account_name,
    access_token="",
    refresh_token="",
    access_token_secret="",
):
    account, _ = ConnectedAccount.objects.get_or_create(platform=platform)
    account.account_id = account_id or ""
    account.account_name = account_name or ""
    account.set_tokens(
        access_token=access_token,
        refresh_token=refresh_token,
        access_token_secret=access_token_secret,
    )
    account.save()
    return account


def _oauth_error(request, message):
    messages.error(request, message)
    return redirect("publisher:accounts")


@require_GET
def accounts(request):
    connected = {
        account.platform: account
        for account in ConnectedAccount.objects.all()
    }
    credentials = {
        "youtube": (
            settings.YOUTUBE_CLIENT_ID and settings.YOUTUBE_CLIENT_SECRET,
            "YOUTUBE_CLIENT_ID and YOUTUBE_CLIENT_SECRET",
        ),
        "instagram": (
            settings.META_APP_ID and settings.META_APP_SECRET,
            "META_APP_ID and META_APP_SECRET",
        ),
        "facebook": (
            settings.META_APP_ID and settings.META_APP_SECRET,
            "META_APP_ID and META_APP_SECRET",
        ),
        "x": (
            settings.X_CLIENT_ID,
            "X_CLIENT_ID (and X_CLIENT_SECRET for Web/Automated app clients)",
        ),
    }
    platforms = [
        {
            "key": platform,
            "label": label,
            "account": connected.get(platform),
            "profile_url": (
                _account_profile_url(platform, connected[platform])
                if platform in connected
                else ""
            ),
            "oauth_ready": bool(credentials[platform][0]),
            "required_settings": credentials[platform][1],
            "callback_url": (
                _callback_url("publisher:youtube_callback")
                if platform == "youtube"
                else _callback_url("publisher:x_callback")
                if platform == "x"
                else _callback_url("publisher:meta_callback")
            ),
        }
        for platform, label in PlatformPublication.Platform.choices
    ]
    return render(request, "publisher/accounts.html", {"platforms": platforms})


@require_GET
def connect(request, platform):
    valid_platforms = {value for value, _ in PlatformPublication.Platform.choices}
    if platform not in valid_platforms:
        return _oauth_error(request, "Unknown platform.")

    if platform == "youtube":
        if not settings.YOUTUBE_CLIENT_ID or not settings.YOUTUBE_CLIENT_SECRET:
            return _oauth_error(
                request,
                "Add YOUTUBE_CLIENT_ID and YOUTUBE_CLIENT_SECRET to .env, then "
                "restart the app to enable YouTube login.",
            )
        callback = _callback_url("publisher:youtube_callback")
        flow = Flow.from_client_config(
            {
                "web": {
                    "client_id": settings.YOUTUBE_CLIENT_ID,
                    "client_secret": settings.YOUTUBE_CLIENT_SECRET,
                    "auth_uri": "https://accounts.google.com/o/oauth2/auth",
                    "token_uri": "https://oauth2.googleapis.com/token",
                    "redirect_uris": [callback],
                }
            },
            scopes=YOUTUBE_SCOPES,
            redirect_uri=callback,
        )
        authorization_url, state = flow.authorization_url(
            access_type="offline",
            include_granted_scopes="true",
            prompt="consent",
        )
        request.session["youtube_oauth_state"] = state
        request.session["youtube_oauth_code_verifier"] = flow.code_verifier
        return redirect(authorization_url)

    if platform in {"instagram", "facebook"}:
        if not settings.META_APP_ID or not settings.META_APP_SECRET:
            return _oauth_error(
                request,
                "Add META_APP_ID and META_APP_SECRET to .env, then restart the app "
                "to enable Meta login.",
            )
        callback = _callback_url("publisher:meta_callback")
        state = secrets.token_urlsafe(32)
        request.session["meta_oauth"] = {"state": state, "platform": platform}
        authorization_url = (
            f"https://www.facebook.com/{settings.META_GRAPH_VERSION}/dialog/oauth?"
            + urlencode(
                {
                    "client_id": settings.META_APP_ID,
                    "redirect_uri": callback,
                    "state": state,
                    "response_type": "code",
                    "scope": ",".join(META_SCOPES[platform]),
                }
            )
        )
        return redirect(authorization_url)

    if not settings.X_CLIENT_ID:
        return _oauth_error(
            request,
            "Add X_CLIENT_ID to .env, then restart the app to "
            "enable X login.",
        )
    callback = _callback_url("publisher:x_callback")
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(
        hashlib.sha256(verifier.encode("ascii")).digest()
    ).decode("ascii").rstrip("=")
    state = secrets.token_urlsafe(32)
    request.session["x_oauth2"] = {"state": state, "verifier": verifier}
    authorization_url = X_AUTHORIZE_URL + "?" + urlencode(
        {
            "response_type": "code",
            "client_id": settings.X_CLIENT_ID,
            "redirect_uri": callback,
            "scope": X_SCOPES,
            "state": state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
    )
    return redirect(authorization_url)


@require_GET
def youtube_callback(request):
    state = request.session.pop("youtube_oauth_state", None)
    code_verifier = request.session.pop("youtube_oauth_code_verifier", None)
    if not state or request.GET.get("state") != state:
        return _oauth_error(
            request, "YouTube authorization state did not match. Try again."
        )
    if request.GET.get("error"):
        return _oauth_error(request, "YouTube authorization was cancelled or denied.")
    if not request.GET.get("code"):
        return _oauth_error(request, "YouTube did not return an authorization code.")
    if not code_verifier:
        return _oauth_error(
            request, "YouTube authorization session expired. Start the connection again."
        )

    callback = _callback_url("publisher:youtube_callback")
    flow = Flow.from_client_config(
        {
            "web": {
                "client_id": settings.YOUTUBE_CLIENT_ID,
                "client_secret": settings.YOUTUBE_CLIENT_SECRET,
                "auth_uri": "https://accounts.google.com/o/oauth2/auth",
                "token_uri": "https://oauth2.googleapis.com/token",
                "redirect_uris": [callback],
            }
        },
        scopes=YOUTUBE_SCOPES,
        state=state,
        redirect_uri=callback,
        code_verifier=code_verifier,
    )
    try:
        flow.fetch_token(code=request.GET["code"])
    except (OAuth2Error, ValueError, requests.RequestException) as exc:
        return _oauth_error(request, f"YouTube authorization failed: {exc}")

    credentials = flow.credentials
    if not credentials.refresh_token:
        return _oauth_error(
            request,
            "Google did not provide a refresh token. Revoke this app in Google "
            "account settings, then connect YouTube again.",
        )
    try:
        youtube = build(
            "youtube", "v3", credentials=credentials, cache_discovery=False
        )
        channels = youtube.channels().list(part="snippet", mine=True).execute()
    except (GoogleAuthError, HttpError, OSError) as exc:
        return _oauth_error(request, f"YouTube channel lookup failed: {exc}")

    channel = next(
        (
            item
            for item in channels.get("items", [])
            if item.get("id") and item.get("snippet", {}).get("title")
        ),
        None,
    )
    if not channel:
        return _oauth_error(
            request, "Google did not return a YouTube channel for this account."
        )
    _save_account(
        "youtube",
        account_id=channel["id"],
        account_name=channel["snippet"]["title"],
        access_token=credentials.token or "",
        refresh_token=credentials.refresh_token,
    )
    messages.success(request, "YouTube account connected.")
    return redirect("publisher:accounts")


def _meta_request(url, **kwargs):
    try:
        response = requests.get(url, timeout=30, **kwargs)
        payload = response.json()
    except (requests.RequestException, ValueError) as exc:
        raise ValueError(f"Meta Graph API request failed: {exc}") from exc
    if not response.ok or "error" in payload:
        error = payload.get("error", {})
        raise ValueError(error.get("message", response.reason))
    return payload


def _meta_access_token(code, callback):
    token_url = f"https://graph.facebook.com/{settings.META_GRAPH_VERSION}/oauth/access_token"
    short_token = _meta_request(
        token_url,
        params={
            "client_id": settings.META_APP_ID,
            "client_secret": settings.META_APP_SECRET,
            "redirect_uri": callback,
            "code": code,
        },
    )["access_token"]
    response = _meta_request(
        token_url,
        params={
            "grant_type": "fb_exchange_token",
            "client_id": settings.META_APP_ID,
            "client_secret": settings.META_APP_SECRET,
            "fb_exchange_token": short_token,
        },
    )
    return response["access_token"]


@require_GET
def meta_callback(request):
    pending = request.session.pop("meta_oauth", None)
    if not pending or request.GET.get("state") != pending.get("state"):
        return _oauth_error(
            request, "Meta authorization state did not match. Try again."
        )
    if request.GET.get("error"):
        return _oauth_error(request, "Meta authorization was cancelled or denied.")
    code = request.GET.get("code")
    if not code:
        return _oauth_error(request, "Meta did not return an authorization code.")

    callback = _callback_url("publisher:meta_callback")
    try:
        access_token = _meta_access_token(code, callback)
        url = (
            f"https://graph.facebook.com/{settings.META_GRAPH_VERSION}/me/accounts"
        )
        pages = []
        while url:
            payload = _meta_request(
                url,
                params=(
                    {
                        "fields": (
                            "id,name,access_token,"
                            "instagram_business_account{id,username}"
                        ),
                        "access_token": access_token,
                    }
                    if not pages
                    else {}
                ),
            )
            pages.extend(payload.get("data", []))
            url = payload.get("paging", {}).get("next")
        platform = pending["platform"]
        eligible = []
        for page in pages:
            instagram_account = page.get("instagram_business_account") or {}
            if page.get("access_token") and (
                platform == "facebook" or instagram_account.get("id")
            ):
                eligible.append(page)
    except (ValueError, KeyError) as exc:
        return _oauth_error(request, f"Meta authorization failed: {exc}")

    if not eligible:
        if platform == "instagram":
            message = (
                "No Instagram professional account linked to an accessible Facebook "
                "Page was found. Connect the accounts and grant the requested permissions."
            )
        else:
            message = "No Facebook Pages available to this account were found."
        return _oauth_error(request, message)

    request.session["meta_account_candidates"] = {
        "platform": platform,
        "pages": [
            {
                "id": page["id"],
                "name": page.get("name", page["id"]),
                "token": encrypt_secret(page["access_token"]),
                "instagram_id": (
                    page.get("instagram_business_account") or {}
                ).get("id", ""),
                "instagram_name": (
                    page.get("instagram_business_account") or {}
                ).get("username", ""),
            }
            for page in eligible
        ],
    }
    return redirect("publisher:select_meta_account")


@require_http_methods(["GET", "POST"])
def select_meta_account(request):
    candidates = request.session.get("meta_account_candidates")
    if not candidates:
        return _oauth_error(request, "Meta account selection expired. Connect again.")
    platform = candidates["platform"]
    pages = candidates["pages"]

    if request.method == "POST":
        selected_id = request.POST.get("page_id")
        page = next((item for item in pages if item["id"] == selected_id), None)
        if page is None:
            return render(
                request,
                "publisher/select_meta_account.html",
                {
                    "platform": platform,
                    "pages": pages,
                    "error": "Select an available account.",
                },
            )

        if platform == "instagram":
            account_id = page["instagram_id"]
            account_name = page["instagram_name"] or page["name"]
        else:
            account_id = page["id"]
            account_name = page["name"]
        _save_account(
            platform,
            account_id=account_id,
            account_name=account_name,
            access_token=decrypt_secret(page["token"]),
        )
        request.session.pop("meta_account_candidates", None)
        messages.success(
            request,
            f"{dict(PlatformPublication.Platform.choices)[platform]} account connected.",
        )
        return redirect("publisher:accounts")

    return render(
        request,
        "publisher/select_meta_account.html",
        {"platform": platform, "pages": pages},
    )


@require_GET
def x_callback(request):
    pending = request.session.pop("x_oauth2", None)
    if not pending or request.GET.get("state") != pending.get("state"):
        return _oauth_error(request, "X authorization state did not match. Try again.")
    if request.GET.get("error"):
        return _oauth_error(request, "X authorization was cancelled or denied.")
    code = request.GET.get("code")
    if not code:
        return _oauth_error(request, "X did not return an authorization code.")
    callback = _callback_url("publisher:x_callback")

    try:
        token = _exchange_x_code(
            code=code,
            verifier=pending["verifier"],
            callback=callback,
        )
        user_response = requests.get(
            X_USER_URL,
            headers={"Authorization": f"Bearer {token['access_token']}"},
            timeout=30,
        )
        user_response.raise_for_status()
        user = user_response.json().get("data", {})
        if not user.get("id"):
            raise ValueError("X did not return the authorized account ID.")
    except (requests.RequestException, KeyError, ValueError) as exc:
        return _oauth_error(request, f"X authorization failed: {exc}")

    _save_account(
        "x",
        account_id=user["id"],
        account_name=user.get("username", "X account"),
        access_token=token["access_token"],
        refresh_token=token.get("refresh_token", ""),
    )
    account = ConnectedAccount.objects.get(platform="x")
    expires_in = token.get("expires_in")
    if expires_in:
        account.expires_at = timezone.now() + timedelta(
            seconds=max(int(expires_in) - 60, 0)
        )
        account.save(update_fields=["expires_at", "updated_at"])
    messages.success(request, "X account connected.")
    return redirect("publisher:accounts")


def _exchange_x_code(code, verifier, callback):
    data = {
        "code": code,
        "grant_type": "authorization_code",
        "redirect_uri": callback,
        "code_verifier": verifier,
    }
    auth = None
    if settings.X_CLIENT_SECRET:
        auth = HTTPBasicAuth(settings.X_CLIENT_ID, settings.X_CLIENT_SECRET)
    else:
        data["client_id"] = settings.X_CLIENT_ID
    try:
        response = requests.post(
            X_TOKEN_URL,
            data=data,
            auth=auth,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            timeout=30,
        )
        payload = response.json()
    except (requests.RequestException, ValueError) as exc:
        raise ValueError(f"X token exchange failed: {exc}") from exc
    if not response.ok or payload.get("error"):
        detail = payload.get("error_description") or payload.get("error")
        raise ValueError(f"X token exchange failed: {detail or response.reason}")
    if not payload.get("access_token"):
        raise ValueError("X did not return an access token.")
    return payload


@require_POST
def disconnect(request, platform):
    account = ConnectedAccount.objects.filter(platform=platform).first()
    if account is not None:
        account.delete()
        messages.success(
            request,
            f"{dict(PlatformPublication.Platform.choices).get(platform, platform)} account disconnected.",
        )
    return redirect("publisher:accounts")
