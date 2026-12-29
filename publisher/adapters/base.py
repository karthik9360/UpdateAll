from abc import ABC, abstractmethod

from ..models import ConnectedAccount


class PublishingError(Exception):
    """A safe, user-visible error returned by a publishing adapter."""


def connected_account(platform):
    try:
        return ConnectedAccount.objects.get(platform=platform)
    except ConnectedAccount.DoesNotExist as exc:
        raise PublishingError(
            f"Connect your {platform.title()} account before publishing."
        ) from exc


class PlatformAdapter(ABC):
    @abstractmethod
    def publish(self, post):
        """Publish a ContentPost and return its public URL, if available."""

    @staticmethod
    def tags_as_hashtags(tags):
        return " ".join(
            f"#{''.join(tag.split())}" for tag in tags if tag.strip()
        )

    @classmethod
    def caption_with_tags(cls, description, tags):
        hashtags = cls.tags_as_hashtags(tags)
        return f"{description}\n\n{hashtags}".strip() if hashtags else description
