"""Base64 to Image: strict, bounded decoding of base64 image text that never stops a workflow."""

import base64
import binascii
import io
import logging

import numpy as np
import torch
from PIL import Image, ImageOps

logger = logging.getLogger(__name__)

# Guard: Pillow's MAX_IMAGE_PIXELS is process-global and other custom nodes set it to None.
# With it disabled, a 68-byte PNG header that claims billions of pixels opens without error,
# so these caps are checked here from the header size and Pillow globals are never mutated.
# Do not replace MAX_PIXELS with a read of Image.MAX_IMAGE_PIXELS.
MAX_INPUT_CHARS = 128 * 1024 * 1024  # raw characters accepted before normalization
MAX_IMAGE_BYTES = 64 * 1024 * 1024  # exact decoded-byte cap, computed before decoding
MAX_PIXELS = 8192 * 8192  # header-size pixel cap, independent of Pillow globals

# Guard: an unrestricted Image.open also accepts EPS (which can reach Ghostscript) and other
# exotic decoders, hence the allow-list plus a post-open check. A multi-picture JPEG opens
# through the JPEG opener but reports format MPO; "MPO" must never be passed to formats=,
# which raises KeyError for it, so it appears only in the post-open list.
OPEN_FORMATS = ("PNG", "JPEG", "WEBP", "GIF", "BMP", "TIFF")
ALLOWED_FORMATS = OPEN_FORMATS + ("MPO",)

PLACEHOLDER_SIZE = 64  # side of the black placeholder
# Guard: "skip" (no image) is the default because a placeholder fed to a model's reference
# image input conditions the generation, while ComfyUI's MiniMax H3 nodes skip a None
# reference image as if the slot were not connected. Do not make "placeholder" the default.
FAILURE_MODES = ("skip", "placeholder")  # on_failure choices; the first is the default

_ASCII_WHITESPACE = str.maketrans("", "", " \t\r\n\f\v")
_SUBTYPE_CHARS = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789.+-")
_PREFIX_HEAD = "data:image/"
_PREFIX_TAIL = ";base64"
_SIXTEEN_BIT_MODES = ("I;16", "I;16L", "I;16B", "I;16N")

_WARNINGS = {
    "empty": "[Base64 to Image] base64_text is empty; no image was decoded.",
    "invalid_base64": "[Base64 to Image] base64_text is not valid base64 image data; no image was decoded.",
    "too_large": "[Base64 to Image] base64_text exceeds the size limit; no image was decoded.",
    "invalid_image": "[Base64 to Image] decoded data is not a valid supported image; no image was decoded.",
    "pixel_limit": "[Base64 to Image] decoded image exceeds the pixel limit; no image was decoded.",
    "error": "[Base64 to Image] unexpected decode failure; no image was decoded.",
}


class _Failure(Exception):
    """Internal signal carrying a status code; never leaves this module."""

    def __init__(self, status):
        super().__init__(status)
        self.status = status


def _payload_from_text(text):
    """Steps 1-6: type, size, whitespace, prefix and padding checks. Returns padded payload."""
    if not isinstance(text, str):
        raise _Failure("empty")
    if len(text) > MAX_INPUT_CHARS:
        raise _Failure("too_large")
    text = text.translate(_ASCII_WHITESPACE)

    # The prefix is matched only at the very start; a "base64," marker elsewhere is never sought.
    if text[:5].lower() == "data:":
        comma = text.find(",")
        if comma < 0:
            raise _Failure("invalid_base64")
        header = text[:comma]
        lowered = header.lower()
        if not (lowered.startswith(_PREFIX_HEAD) and lowered.endswith(_PREFIX_TAIL)):
            raise _Failure("invalid_base64")
        subtype = header[len(_PREFIX_HEAD):len(header) - len(_PREFIX_TAIL)]
        if not subtype or any(char not in _SUBTYPE_CHARS for char in subtype):
            raise _Failure("invalid_base64")
        text = text[comma + 1:]

    if not text:
        raise _Failure("empty")

    pad = len(text) - len(text.rstrip("="))
    core = len(text) - pad
    if pad > 2 or core % 4 == 1:
        raise _Failure("invalid_base64")
    if core * 3 // 4 > MAX_IMAGE_BYTES:
        raise _Failure("too_large")
    # Explicit padding rule: the result must not depend on how a Python version's
    # b64decode(validate=True) treats missing or surplus padding.
    needed = (4 - core % 4) % 4
    if pad == 0:
        return text + "=" * needed
    if pad != needed:
        raise _Failure("invalid_base64")
    return text


def _decode_bytes(payload):
    """Step 7: strict standard-alphabet decode."""
    try:
        return base64.b64decode(payload, validate=True)
    except (binascii.Error, ValueError):
        raise _Failure("invalid_base64") from None


def _pixels_from_bytes(data):
    """Steps 8-13: open, check and convert with Pillow. Returns (rgb, mask) float32 arrays."""
    try:
        with Image.open(io.BytesIO(data), formats=OPEN_FORMATS) as opened:
            if opened.format not in ALLOWED_FORMATS:
                raise _Failure("invalid_image")
            width, height = opened.size
            if width * height > MAX_PIXELS:
                raise _Failure("pixel_limit")
            opened.seek(0)
            transparency = opened.info.get("transparency")
            image = ImageOps.exif_transpose(opened)
            mode = image.mode
            if mode in _SIXTEEN_BIT_MODES:
                values = np.array(image).astype(np.float32)
                rgb = np.repeat((values / 65535.0)[:, :, None], 3, axis=2)
                if isinstance(transparency, int) and not isinstance(transparency, bool):
                    mask = (np.array(image) == transparency).astype(np.float32)
                else:
                    mask = np.zeros(values.shape, dtype=np.float32)
                return rgb, mask
            if mode in ("I", "F"):
                raise _Failure("invalid_image")
            bands = image.getbands()
            has_alpha = "A" in bands or "a" in bands or "transparency" in image.info
            if has_alpha:
                pixels = np.array(image.convert("RGBA"), dtype=np.float32) / 255.0
                return pixels[:, :, :3], 1.0 - pixels[:, :, 3]
            rgb = np.array(image.convert("RGB"), dtype=np.float32) / 255.0
            return rgb, np.zeros(rgb.shape[:2], dtype=np.float32)
    except _Failure:
        raise
    except Image.DecompressionBombError:
        raise _Failure("pixel_limit") from None
    except MemoryError:
        raise
    except Exception:
        # Corrupt data makes Pillow raise many unrelated types (SyntaxError, struct.error,
        # KeyError, EOFError, ...), so a narrow list would let one escape and stop the prompt.
        raise _Failure("invalid_image") from None


def _failure_result(status, placeholder):
    """Built from constants only, never from Pillow or input data."""
    if placeholder:
        size = PLACEHOLDER_SIZE
        image = torch.zeros((1, size, size, 3), dtype=torch.float32)
        mask = torch.zeros((1, size, size), dtype=torch.float32)
        return (image, mask, size, size, False, status)
    return (None, None, 0, 0, False, status)


class Base64ToImage:
    @classmethod
    def INPUT_TYPES(cls):
        return {
            "optional": {
                "base64_text": (
                    "STRING",
                    {
                        "default": "",
                        "multiline": True,
                        "tooltip": (
                            "Base64-encoded image data. An optional leading data:image/...;base64, prefix "
                            "and ASCII whitespace are accepted. Empty or invalid input does not stop the "
                            "workflow: it prints a terminal warning and outputs what on_failure selects."
                        ),
                    },
                ),
                "on_failure": (
                    list(FAILURE_MODES),
                    {
                        "default": FAILURE_MODES[0],
                        "tooltip": (
                            "What to output when no image can be decoded. skip: no image, so optional image "
                            "inputs (such as MiniMax H3 reference images) act as if not connected; nodes that "
                            "require an image will fail. placeholder: a black 64 x 64 image that any node "
                            "accepts, but a model treats it as a real image."
                        ),
                    },
                ),
            }
        }

    RETURN_TYPES = ("IMAGE", "MASK", "INT", "INT", "BOOLEAN", "STRING")
    RETURN_NAMES = ("image", "mask", "width", "height", "loaded", "status")
    OUTPUT_TOOLTIPS = (
        "Decoded image as a single-frame RGB image batch. When nothing was decoded: no image (skip) or a "
        "black 64 x 64 placeholder (placeholder).",
        "Mask from the image alpha channel (1 where transparent), all zeros when the image has no alpha. "
        "When nothing was decoded: no mask (skip) or zeros (placeholder).",
        "Width of the decoded image in pixels, after EXIF orientation; 0 (skip) or 64 (placeholder) when "
        "nothing was decoded.",
        "Height of the decoded image in pixels, after EXIF orientation; 0 (skip) or 64 (placeholder) when "
        "nothing was decoded.",
        "True when an image was decoded; False otherwise.",
        "ok, empty, invalid_base64, too_large, invalid_image, pixel_limit or error.",
    )
    FUNCTION = "base64_to_image"
    CATEGORY = "ComfyUI Text Processor/Image"
    DESCRIPTION = (
        "Decodes base64 or data-URI image text into IMAGE and MASK outputs with strict validation and size "
        "limits. On failure it warns in the terminal and outputs no image or a placeholder, and never stops "
        "the workflow."
    )
    SEARCH_ALIASES = [
        "base64 to image",
        "decode base64 image",
        "data uri to image",
        "load image from base64",
        "base64 image loader",
    ]

    def base64_to_image(self, base64_text=None, on_failure="skip"):
        # Type check first so an odd value cannot raise inside the comparison.
        placeholder = isinstance(on_failure, str) and on_failure == "placeholder"
        # Guard (owner requirement): this node must never raise. ComfyUI ends the whole prompt when
        # a node raises, so every Exception becomes the on_failure result plus one static warning.
        # BaseException subclasses outside Exception (KeyboardInterrupt, SystemExit) still propagate.
        try:
            rgb, mask = _pixels_from_bytes(_decode_bytes(_payload_from_text(base64_text)))
            image_tensor = torch.from_numpy(np.ascontiguousarray(rgb, dtype=np.float32)).unsqueeze(0)
            mask_tensor = torch.from_numpy(np.ascontiguousarray(mask, dtype=np.float32)).unsqueeze(0)
            height, width = int(image_tensor.shape[1]), int(image_tensor.shape[2])
            return (image_tensor, mask_tensor, width, height, True, "ok")
        except _Failure as failure:
            status = failure.status
        except Exception:
            status = "error"
        logger.warning(_WARNINGS[status])
        return _failure_result(status, placeholder)


NODE_CLASS_MAPPINGS = {
    "TP_Base64ToImage": Base64ToImage,
}

NODE_DISPLAY_NAME_MAPPINGS = {
    "TP_Base64ToImage": "Base64 to Image",
}
