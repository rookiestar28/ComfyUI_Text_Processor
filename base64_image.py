"""Base64 to Image: strict, bounded decoding of base64 image text, and encoding of an image to it.

Neither direction stops a workflow or influences the result of the other.
"""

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
# The encoder keeps the two caps above as well, so its own decoder accepts every text it gives out. These are
# the largest sides of the formats, measured with Pillow 12.3.0: larger ones fail inside the codec, and
# libjpeg also prints to the terminal itself.
SIDE_LIMITS = {"JPEG": 65500, "WEBP": 16383}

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
ENCODE_FORMATS = ("PNG", "JPEG", "WEBP")  # the first is the default
DEFAULT_QUALITY = 95
_MIME_TYPES = {"PNG": "image/png", "JPEG": "image/jpeg", "WEBP": "image/webp"}
# Guard: an unconnected optional input is left out of the call, while a connected node that gave nothing
# hands over None. A default of None would print a warning in every workflow that only decodes.
_NOT_CONNECTED = object()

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

# Its own table: four codes exist in both directions with different texts.
_ENCODE_WARNINGS = {
    "empty": "[Base64 to Image] encode_image gave no image; no base64 text was made.",
    "invalid_image": "[Base64 to Image] encode_image is not a usable image; no base64 text was made.",
    "invalid_mask": "[Base64 to Image] encode_mask does not fit the image; no base64 text was made.",
    "invalid_option": "[Base64 to Image] encode_format or encode_quality is not valid; no base64 text was made.",
    "too_large": "[Base64 to Image] the image exceeds the encoding limits; no base64 text was made.",
    "error": "[Base64 to Image] unexpected encode failure; no base64 text was made.",
}
_ENCODE_NOTICES = {
    "batch": "[Base64 to Image] only the first image of the batch was encoded.",
    "transparency": "[Base64 to Image] JPEG has no transparency; it was dropped.",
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


def _is_blank(text):
    """No text at all, or nothing but the ASCII white space that the decoder removes."""
    return text is None or (isinstance(text, str) and not text.translate(_ASCII_WHITESPACE))


def _first_image(image):
    """The first image as a height x width x channels tensor, and how many images there were."""
    if image is None:
        raise _Failure("empty")
    # Integer images are refused: 0..255 values would be clipped to 0..1 and come out almost white.
    if not isinstance(image, torch.Tensor) or not image.is_floating_point() or image.ndim not in (3, 4):
        raise _Failure("invalid_image")
    count = 1
    if image.ndim == 4:
        count = image.shape[0]
        if count == 0:
            raise _Failure("empty")
        image = image[0]
    height, width, channels = image.shape
    if height == 0 or width == 0 or channels not in (1, 3, 4):
        raise _Failure("invalid_image")
    return image, count


def _unit_values(tensor):
    """The tensor on the CPU, within 0..1: NaN and -inf become 0, +inf becomes 1. The input stays as it is."""
    values = tensor.detach().to(device="cpu", dtype=torch.float32).numpy()
    return np.clip(np.nan_to_num(values, nan=0.0, posinf=1.0, neginf=0.0), 0.0, 1.0)


def _bytes_of(values):
    return np.ascontiguousarray(np.rint(values * 255.0).astype(np.uint8))


def _alpha_of(mask, height, width):
    """The transparency channel of a mask, where 1 means transparent."""
    if (
        not isinstance(mask, torch.Tensor)
        or not (mask.is_floating_point() or mask.dtype == torch.bool)
        or mask.ndim not in (2, 3)
    ):
        raise _Failure("invalid_mask")
    if mask.ndim == 3:
        if mask.shape[0] == 0:
            raise _Failure("invalid_mask")
        mask = mask[0]
    if tuple(mask.shape) != (height, width):
        raise _Failure("invalid_mask")  # never a guessed transparency
    # IMPORTANT: clean the mask before inverting it, so that NaN means opaque and not transparent.
    return _bytes_of(1.0 - _unit_values(mask))


def _encoded_bytes(image, mask, encode_format, encode_quality):
    """Returns the file bytes and the notices to print."""
    if not isinstance(encode_format, str) or encode_format not in ENCODE_FORMATS:
        raise _Failure("invalid_option")
    if not isinstance(encode_quality, int) or isinstance(encode_quality, bool) or not 1 <= encode_quality <= 100:
        raise _Failure("invalid_option")
    image, count = _first_image(image)
    height, width, channels = image.shape
    # Before any conversion, which would take memory for a picture that cannot be written.
    side_limit = SIDE_LIMITS.get(encode_format)
    if width * height > MAX_PIXELS or (side_limit is not None and max(width, height) > side_limit):
        raise _Failure("too_large")

    pixels = _bytes_of(_unit_values(image))
    if mask is not None:
        alpha = _alpha_of(mask, height, width)
        colors = pixels[:, :, :1] if channels == 1 else pixels[:, :, :3]  # a fourth channel is replaced
        pixels = np.ascontiguousarray(np.dstack((colors, alpha)))
    elif channels == 1:
        pixels = pixels[:, :, 0]
    picture = Image.fromarray(pixels)  # L, LA, RGB or RGBA, by the number of channels

    notices = ["batch"] if count > 1 else []
    options = {}
    if encode_format == "JPEG":
        if picture.mode in ("LA", "RGBA"):
            if picture.getchannel("A").getextrema()[0] < 255:
                notices.append("transparency")
            picture = picture.convert(picture.mode[:-1])
    elif encode_format == "WEBP" and picture.mode in ("L", "LA"):
        picture = picture.convert("RGB" if picture.mode == "L" else "RGBA")
    if encode_format != "PNG":
        options["quality"] = encode_quality
    buffer = io.BytesIO()
    picture.save(buffer, encode_format, **options)  # no metadata is passed
    data = buffer.getvalue()
    if len(data) > MAX_IMAGE_BYTES:
        raise _Failure("too_large")
    return data, notices


def _encode_outputs(image, mask, encode_format, encode_quality):
    """The outputs base64, data_uri, mime_type and encode_status; an Exception never leaves."""
    if image is _NOT_CONNECTED:
        return ("", "", "", "off")
    try:
        data, notices = _encoded_bytes(image, mask, encode_format, encode_quality)
        text = base64.b64encode(data).decode("ascii")
        mime = _MIME_TYPES[encode_format]
        outputs = (text, f"data:{mime};base64,{text}", mime, "ok")
    except _Failure as failure:
        status = failure.status
    except Exception:
        status = "error"
    else:
        for notice in notices:
            logger.warning(_ENCODE_NOTICES[notice])
        return outputs
    logger.warning(_ENCODE_WARNINGS[status])
    return ("", "", "", status)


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
                "encode_image": (
                    "IMAGE",
                    {
                        "tooltip": (
                            "Image to give out as base64 text; only the first image of a batch is encoded. Not "
                            "connected: nothing is encoded."
                        ),
                    },
                ),
                "encode_mask": (
                    "MASK",
                    {
                        "tooltip": (
                            "Stored as transparency of encode_image (1 is transparent) in PNG and WEBP; JPEG has "
                            "none. Used only when encode_image is connected."
                        ),
                    },
                ),
                "encode_format": (
                    list(ENCODE_FORMATS),
                    {
                        "default": ENCODE_FORMATS[0],
                        "tooltip": "File format of the encoded image. PNG is lossless.",
                    },
                ),
                "encode_quality": (
                    "INT",
                    {
                        "default": DEFAULT_QUALITY,
                        "min": 1,
                        "max": 100,
                        "tooltip": "Quality of JPEG and WEBP; PNG ignores it.",
                    },
                ),
            }
        }

    RETURN_TYPES = ("IMAGE", "MASK", "INT", "INT", "BOOLEAN", "STRING", "STRING", "STRING", "STRING", "STRING")
    RETURN_NAMES = (
        "image", "mask", "width", "height", "loaded", "status", "base64", "data_uri", "mime_type", "encode_status",
    )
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
        "encode_image as base64 text in one line; empty when nothing was encoded.",
        "The same text with its data:<type>;base64, prefix; empty when nothing was encoded.",
        "image/png, image/jpeg or image/webp; empty when nothing was encoded.",
        "off, ok, empty, invalid_image, invalid_mask, invalid_option, too_large or error.",
    )
    FUNCTION = "base64_to_image"
    CATEGORY = "ComfyUI Text Processor/Image"
    DESCRIPTION = (
        "Decodes base64 or data-URI image text into IMAGE and MASK outputs with strict validation and size "
        "limits, and encodes a connected image to base64 or data-URI text. On failure it warns in the terminal "
        "and never stops the workflow."
    )
    SEARCH_ALIASES = [
        "base64 to image",
        "decode base64 image",
        "data uri to image",
        "load image from base64",
        "base64 image loader",
        "image to base64",
        "encode image base64",
        "image to data uri",
    ]

    def base64_to_image(self, base64_text=None, on_failure="skip", encode_image=_NOT_CONNECTED, encode_mask=None,
                        encode_format=ENCODE_FORMATS[0], encode_quality=DEFAULT_QUALITY):
        # IMPORTANT: the encode values are appended here only, never in _failure_result: Advanced Image Loader
        # uses that helper and appends its own output.
        return (
            *self._decoded_outputs(base64_text, on_failure, encode_image is not _NOT_CONNECTED),
            *_encode_outputs(encode_image, encode_mask, encode_format, encode_quality),
        )

    @staticmethod
    def _decoded_outputs(base64_text, on_failure, encoding):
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
        # A node used only to encode has no text to decode; that is no news for the terminal.
        if not (encoding and status == "empty" and _is_blank(base64_text)):
            logger.warning(_WARNINGS[status])
        return _failure_result(status, placeholder)


NODE_CLASS_MAPPINGS = {
    "TP_Base64ToImage": Base64ToImage,
}

NODE_DISPLAY_NAME_MAPPINGS = {
    "TP_Base64ToImage": "Base64 to Image",
}
