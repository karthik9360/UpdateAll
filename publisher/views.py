from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render

from .forms import PublishForm
from .models import ConnectedAccount, ContentPost, PlatformPublication
from .tasks import publish_to_platform


def upload(request):
    if request.method == "POST":
        form = PublishForm(request.POST, request.FILES)
        if form.is_valid():
            connected = set(
                ConnectedAccount.objects.filter(
                    platform__in=form.cleaned_data["platforms"]
                ).values_list("platform", flat=True)
            )
            unavailable = [
                platform
                for platform in form.cleaned_data["platforms"]
                if platform not in connected
            ]
            if unavailable:
                labels = ", ".join(
                    dict(PlatformPublication.Platform.choices)[platform]
                    for platform in unavailable
                )
                form.add_error(
                    "platforms",
                    f"Connect these accounts before publishing: {labels}.",
                )
                return render(
                    request,
                    "publisher/upload.html",
                    {
                        "form": form,
                        "connected_platforms": connected,
                    },
                )

            post = ContentPost.objects.create(
                media=form.cleaned_data.get("media"),
                description=form.cleaned_data["description"],
                tags=form.cleaned_data["tags"],
            )
            for platform in form.cleaned_data["platforms"]:
                publication = PlatformPublication.objects.create(
                    post=post, platform=platform
                )
                try:
                    publish_to_platform.delay(publication.pk)
                except Exception as exc:
                    publication.status = PlatformPublication.Status.FAILED
                    publication.error_message = (
                        f"Could not queue upload. Check that the background worker and "
                        f"broker are running. Details: {exc}"
                    )
                    publication.save(
                        update_fields=["status", "error_message", "updated_at"]
                    )
            return redirect("publisher:detail", post_id=post.pk)
    else:
        form = PublishForm()
    connected_platforms = set(
        ConnectedAccount.objects.values_list("platform", flat=True)
    )
    return render(
        request,
        "publisher/upload.html",
        {"form": form, "connected_platforms": connected_platforms},
    )


def history(request):
    posts = ContentPost.objects.prefetch_related("publications")
    return render(request, "publisher/history.html", {"posts": posts})


def detail(request, post_id):
    post = get_object_or_404(
        ContentPost.objects.prefetch_related("publications"), pk=post_id
    )
    return render(request, "publisher/detail.html", {"post": post})
