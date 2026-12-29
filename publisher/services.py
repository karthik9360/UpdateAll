from .adapters import ADAPTERS


def publish(post, platform):
    adapter_class = ADAPTERS.get(platform)
    if adapter_class is None:
        raise ValueError(f"No publishing adapter is registered for {platform}.")
    return adapter_class().publish(post)
