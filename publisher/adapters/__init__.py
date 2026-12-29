from .facebook import FacebookAdapter
from .instagram import InstagramAdapter
from .x import XAdapter
from .youtube import YouTubeAdapter

ADAPTERS = {
    "youtube": YouTubeAdapter,
    "instagram": InstagramAdapter,
    "x": XAdapter,
    "facebook": FacebookAdapter,
}
