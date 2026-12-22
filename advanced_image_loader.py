"""Advanced Image Loader: one image from an uploaded file or base64 text; never stops a workflow."""

import hashlib
import logging
import ntpath
import os
import re

import folder_paths
import numpy as np
import torch

try:
    from .base64_image import (
        FAILURE_MODES,
        MAX_IMAGE_BYTES,
        _decode_bytes,
        _Failure,
        _failure_result,
        _payload_from_text,
        _pixels_from_bytes,
    )
except ImportError:
    # IMPORTANT: retain direct-module discovery for the repository's unittest lane.
    from base64_image import (
        FAILURE_MODES,
        MAX_IMAGE_BYTES,
        _decode_bytes,
        _Failure,
        _failure_result,
        _payload_from_text,
        _pixels_from_bytes,
    )

logger = logging.getLogger(__name__)

INPUT_MODES = ("upload", "base64")  # the first is the default; append later modes, never reorder
NO_FILE = ""  # first image choice, so that base64 mode needs no file in the input folder

# File types of the decoder's allow-list; the list is only a convenience, the decoder still decides.
_IMAGE_EXTENSIONS = (
    ".png", ".apng", ".jpg", ".jpeg", ".jpe", ".jfif", ".mpo", ".webp", ".gif", ".bmp", ".dib", ".tif", ".tiff",
)

_WARNINGS = {
    "empty": "[Advanced Image Loader] no file is selected or base64_text is empty; no image was loaded.",
    "file_not_found": "[Advanced Image Loader] the selected file was not found in the ComfyUI folders; "
    "no image was loaded.",
    "invalid_base64": "[Advanced Image Loader] base64_text is not valid base64 image data; no image was loaded.",
    "too_large": "[Advanced Image Loader] the input exceeds the size limit; no image was loaded.",
    "invalid_image": "[Advanced Image Loader] the data is not a valid supported image; no image was loaded.",
    "pixel_limit": "[Advanced Image Loader] the image exceeds the pixel limit; no image was loaded.",
    "error": "[Advanced Image Loader] unexpected load failure; no image was loaded.",
}


def _is_listed(entry):
    if not entry.name.lower().endswith(_IMAGE_EXTENSIONS) or _is_refused_by_text(entry.name):
        return False
    try:
        return entry.is_file()
    except OSError:
        return False  # one broken link must not empty the whole list


def _input_images():
    """Top level of the input folder, like Core's LoadImage; an unreadable folder gives no files."""
    try:
        with os.scandir(folder_paths.get_input_directory()) as entries:
            return sorted(entry.name for entry in entries if _is_listed(entry))
    except OSError:
        return []


def _is_refused_by_text(name):
    """True for every name whose text alone leads out of its folder; needs no file-system call."""
    if "\0" in name or name[:1] in ("/", "\\") or ntpath.splitdrive(name)[0]:
        return True
    if os.name == "nt" and ":" in name:
        return True  # alternate data stream
    # Windows drops trailing dots and spaces, so ".. " and "..." must not count as ordinary names.
    return any(part not in ("", ".") and not part.strip(" .") for part in re.split(r"[\\/]", name))


def _read_upload(image):
    """Returns the bytes of a file inside ComfyUI's input, output or temp folder."""
    if not isinstance(image, str) or not image:
        raise _Failure("empty")
    name, root = folder_paths.annotated_filepath(image)
    # CRITICAL: keep this text check before every file-system call. On Windows, resolving or opening a
    # UNC name contacts that host, so a workflow could make this machine connect to it. Do not replace
    # this function with folder_paths.get_annotated_filepath: the oldest supported Core does not keep
    # its result inside the folder.
    if _is_refused_by_text(name):
        raise _Failure("file_not_found")
    try:
        root = os.path.realpath(folder_paths.get_input_directory() if root is None else root)
        path = os.path.realpath(os.path.join(root, name))
        # Guard: this second check refuses links that lead out of the folder. Refused, missing and
        # unreadable files share one status, so the node cannot reveal which files exist.
        if os.path.commonpath((root, path)) != root or not os.path.isfile(path):
            raise _Failure("file_not_found")
        with open(path, "rb") as stream:
            data = stream.read(MAX_IMAGE_BYTES + 1)
    except (OSError, ValueError):
        raise _Failure("file_not_found") from None
    if len(data) > MAX_IMAGE_BYTES:
        raise _Failure("too_large")
    return data


class AdvancedImageLoader:
    @classmethod
    def INPUT_TYPES(cls):
        # Guard: saved workflows restore widget values by position, so append a later input (such as a
        # URL) as the last optional one; anywhere else it shifts saved values. The frontend adds its
        # upload button after all inputs and saves the text "image" for it, so an old workflow puts that
        # text into the first input appended later: ignore such an input unless its own mode is selected.
        # The upload button appears only when image stays in required.
        return {
            "required": {
                "input_mode": (
                    list(INPUT_MODES),
                    {
                        "default": INPUT_MODES[0],
                        "tooltip": (
                            "Where the image comes from. upload: the file selected in image. "
                            "base64: the text in base64_text. The other input is ignored."
                        ),
                    },
                ),
                "image": (
                    [NO_FILE, *_input_images()],
                    {
                        "default": NO_FILE,
                        "image_upload": True,
                        "tooltip": (
                            "Image file in the ComfyUI input folder, used when input_mode is upload. "
                            "Select one, upload, drop or paste it."
                        ),
                    },
                ),
            },
            "optional": {
                "base64_text": (
                    "STRING",
                    {
                        "default": "",
                        "multiline": True,
                        "tooltip": (
                            "Base64-encoded image data, used when input_mode is base64. An optional leading "
                            "data:image/...;base64, prefix and ASCII whitespace are accepted."
                        ),
                    },
                ),
                "on_failure": (
                    list(FAILURE_MODES),
                    {
                        "default": FAILURE_MODES[0],
                        "tooltip": (
                            "What to output when no image can be loaded. skip: no image, so optional image "
                            "inputs act as if not connected; nodes that require an image may fail. "
                            "placeholder: a black 64 x 64 image that any node accepts, but a model treats it "
                            "as a real image."
                        ),
                    },
                ),
            },
        }

    RETURN_TYPES = ("IMAGE", "MASK", "INT", "INT", "BOOLEAN", "STRING")
    RETURN_NAMES = ("image", "mask", "width", "height", "loaded", "status")
    OUTPUT_TOOLTIPS = (
        "Loaded image as a single-frame RGB image batch. When nothing was loaded: no image (skip) or a "
        "black 64 x 64 placeholder (placeholder).",
        "Mask from the image alpha channel (1 where transparent), all zeros when the image has no alpha. "
        "When nothing was loaded: no mask (skip) or zeros (placeholder).",
        "Width of the image in pixels, after EXIF orientation; 0 (skip) or 64 (placeholder) when nothing "
        "was loaded.",
        "Height of the image in pixels, after EXIF orientation; 0 (skip) or 64 (placeholder) when nothing "
        "was loaded.",
        "True when an image was loaded; False otherwise.",
        "ok, empty, file_not_found, invalid_base64, too_large, invalid_image, pixel_limit or error.",
    )
    FUNCTION = "load_image"
    CATEGORY = "ComfyUI Text Processor/Image"
    DESCRIPTION = (
        "Loads an image from an uploaded file or from base64 or data-URI text into IMAGE and MASK outputs, "
        "with strict validation and size limits. On failure it warns in the terminal and outputs no image or "
        "a placeholder, and never stops the workflow."
    )
    SEARCH_ALIASES = [
        "advanced image loader",
        "load image",
        "upload image",
        "image from file",
        "load base64 image",
    ]

    @classmethod
    def VALIDATE_INPUTS(cls, image=None):
        # Guard: naming image here switches off Core's list check for that input only, so a pasted file,
        # a file in a subfolder and a deleted file all reach the node, where on_failure decides. Do not
        # add **kwargs: it would switch the check off for every input. The default keeps a prompt without
        # the image key on Core's own "required input is missing" error instead of a TypeError here.
        return True

    @classmethod
    def IS_CHANGED(cls, input_mode=None, image=None, base64_text=None, on_failure=None):
        if input_mode == "base64":
            return "base64"  # the text is part of Core's own cache key
        # Core passes None for a linked input, whose value is unknown here. NaN never equals itself, so
        # the node then runs every time instead of returning a stale image.
        if input_mode is None or image is None:
            return float("nan")
        try:
            return hashlib.sha256(_read_upload(image)).hexdigest()
        except _Failure as failure:
            return failure.status
        except Exception:
            return float("nan")

    def load_image(self, input_mode="upload", image=NO_FILE, base64_text="", on_failure="skip"):
        # Type check first so an odd value cannot raise inside the comparison.
        placeholder = isinstance(on_failure, str) and on_failure == "placeholder"
        # Guard: this node must never raise. ComfyUI ends the whole prompt when a node raises, so every
        # Exception becomes the on_failure result plus one static warning. BaseException subclasses
        # outside Exception (KeyboardInterrupt, SystemExit) still propagate.
        try:
            if isinstance(input_mode, str) and input_mode == "base64":
                data = _decode_bytes(_payload_from_text(base64_text))
            else:
                data = _read_upload(image)
            rgb, mask = _pixels_from_bytes(data)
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
    "TP_AdvancedImageLoader": AdvancedImageLoader,
}

NODE_DISPLAY_NAME_MAPPINGS = {
    "TP_AdvancedImageLoader": "Advanced Image Loader",
}
