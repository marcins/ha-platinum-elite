"""Brand images shipped with the integration."""

from pathlib import Path

from homeassistant.core import HomeAssistant
from homeassistant.loader import async_get_custom_components
from PIL import Image

from custom_components.platinum_elite.const import DOMAIN

BRAND_DIR = Path(__file__).parent.parent / "custom_components" / DOMAIN / "brand"


async def test_brand_detected(hass: HomeAssistant) -> None:
    """Home Assistant serves brand images from the integration's brand folder."""
    integration = (await async_get_custom_components(hass))[DOMAIN]
    assert integration.has_branding


def test_brand_image_sizes() -> None:
    """Icons are square PNGs at 256 px and 512 px (@2x), with transparency."""
    for name, size in (
        ("icon.png", 256),
        ("icon@2x.png", 512),
        ("dark_icon.png", 256),
        ("dark_icon@2x.png", 512),
    ):
        with Image.open(BRAND_DIR / name) as image:
            assert image.format == "PNG"
            assert image.size == (size, size)
            assert image.mode == "RGBA"
