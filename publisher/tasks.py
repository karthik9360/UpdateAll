from celery import shared_task

from .adapters.base import PublishingError
from .models import PlatformPublication
from .services import publish


@shared_task
def publish_to_platform(publication_id):
    publication = PlatformPublication.objects.select_related("post").get(
        pk=publication_id
    )
    if publication.status in {
        PlatformPublication.Status.SUCCEEDED,
        PlatformPublication.Status.UPLOADING,
    }:
        return publication.status

    publication.status = PlatformPublication.Status.UPLOADING
    publication.error_message = ""
    publication.save(update_fields=["status", "error_message", "updated_at"])
    try:
        url = publish(publication.post, publication.platform)
    except (PublishingError, ValueError) as exc:
        publication.status = PlatformPublication.Status.FAILED
        publication.error_message = str(exc)
        publication.save(update_fields=["status", "error_message", "updated_at"])
        return publication.status
    except Exception as exc:
        publication.status = PlatformPublication.Status.FAILED
        publication.error_message = f"Unexpected publishing error: {exc}"
        publication.save(update_fields=["status", "error_message", "updated_at"])
        return publication.status

    publication.status = PlatformPublication.Status.SUCCEEDED
    publication.published_url = url or ""
    publication.save(update_fields=["status", "published_url", "updated_at"])
    return publication.status
