from django.urls import path

from . import views
from . import oauth_views

app_name = "publisher"
urlpatterns = [
    path("", views.upload, name="upload"),
    path("accounts/", oauth_views.accounts, name="accounts"),
    path("accounts/connect/<str:platform>/", oauth_views.connect, name="connect"),
    path("accounts/disconnect/<str:platform>/", oauth_views.disconnect, name="disconnect"),
    path("oauth/youtube/callback/", oauth_views.youtube_callback, name="youtube_callback"),
    path("oauth/meta/callback/", oauth_views.meta_callback, name="meta_callback"),
    path("oauth/x/callback/", oauth_views.x_callback, name="x_callback"),
    path(
        "accounts/select-meta/",
        oauth_views.select_meta_account,
        name="select_meta_account",
    ),
    path("history/", views.history, name="history"),
    path("posts/<int:post_id>/", views.detail, name="detail"),
]
