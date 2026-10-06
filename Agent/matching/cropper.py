"""Image cropping and encoding utilities

Provides image cropping for semantic annotation in the matching module:
- Rect: a rectangle dataclass describing the crop extent
- crop_image_to_bytes: crops a region from the design screenshot, returns PNG bytes

Small crops are upscaled automatically to the model's minimum input size (28x28).
"""

from __future__ import annotations

import io
from dataclasses import dataclass
from typing import Optional, Tuple

from PIL import Image

MIN_MODEL_INPUT_SIZE = 28


@dataclass(frozen=True)
class Rect:
    """Rectangle dataclass describing the crop extent; frozen to stay hashable."""
    x: float
    y: float
    width: float
    height: float

    def to_tuple(self) -> Tuple[int, int, int, int]:
        """Convert to PIL crop format (left, top, right, bottom)."""
        left = int(self.x)
        top = int(self.y)
        right = int(self.x + self.width)
        bottom = int(self.y + self.height)
        return (left, top, right, bottom)


def crop_image_to_bytes(full_image: Image.Image, rect: Rect) -> Optional[bytes]:
    """Crop the given rectangle from the design screenshot, returning PNG bytes."""
    try:
        left, top, right, bottom = rect.to_tuple()
        left = max(0, left)
        top = max(0, top)
        right = min(full_image.width, right)
        bottom = min(full_image.height, bottom)
        if right <= left or bottom <= top:
            return None

        cropped = full_image.crop((left, top, right, bottom))
        crop_w, crop_h = cropped.size

        # Upscale small crops to the model's minimum input size.
        if crop_w < MIN_MODEL_INPUT_SIZE or crop_h < MIN_MODEL_INPUT_SIZE:
            scale = max(MIN_MODEL_INPUT_SIZE / crop_w, MIN_MODEL_INPUT_SIZE / crop_h)
            new_w = int(round(crop_w * scale))
            new_h = int(round(crop_h * scale))
            cropped = cropped.resize((new_w, new_h), Image.LANCZOS)

        buffer = io.BytesIO()
        cropped.save(buffer, format="PNG")
        return buffer.getvalue()
    except Exception:
        return None
