"""Advanced Image Loader: one image from an uploaded file, base64 text or a folder; never stops a workflow."""

import hashlib
import logging
import os
import random
import re
import threading
from collections import OrderedDict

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
    from .image_folders import AllowedFolders, FolderRefused, resolve_file, resolve_folder
    from .image_folders import is_refused_by_text as _is_refused_by_text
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
    from image_folders import AllowedFolders, FolderRefused, resolve_file, resolve_folder
    from image_folders import is_refused_by_text as _is_refused_by_text

logger = logging.getLogger(__name__)

INPUT_MODES = ("upload", "base64", "folder")  # the first is the default; append later modes, never reorder
NO_FILE = ""  # first image choice, so that base64 mode needs no file in the input folder
FOLDER_ORDERS = ("random", "sequential")  # the first is the default
MAX_FOLDER_RESTART = 0x7FFFFFFF
_MAX_PROGRESS = 256  # loader positions kept in memory; the least recently used one is dropped first
_RANDOM = random.SystemRandom()  # never the global generator: other nodes seed it

# File types of the decoder's allow-list; the list is only a convenience, the decoder still decides.
_IMAGE_EXTENSIONS = (
    ".png", ".apng", ".jpg", ".jpeg", ".jpe", ".jfif", ".mpo", ".webp", ".gif", ".bmp", ".dib", ".tif", ".tiff",
)

_WARNINGS = {
    "empty": "[Advanced Image Loader] no file is selected, or base64_text or folder_path is empty; "
    "no image was loaded.",
    "file_not_found": "[Advanced Image Loader] the selected file was not found in the ComfyUI folders; "
    "no image was loaded.",
    "invalid_base64": "[Advanced Image Loader] base64_text is not valid base64 image data; no image was loaded.",
    "too_large": "[Advanced Image Loader] the input exceeds the size limit; no image was loaded.",
    "invalid_image": "[Advanced Image Loader] the data is not a valid supported image; no image was loaded.",
    "pixel_limit": "[Advanced Image Loader] the image exceeds the pixel limit; no image was loaded.",
    "error": "[Advanced Image Loader] unexpected load failure; no image was loaded.",
    "folder_not_found": "[Advanced Image Loader] the folder is missing, unreadable or not allowed; "
    "no image was loaded.",
    "no_images": "[Advanced Image Loader] the folder holds no image file; no image was loaded.",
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


def _find_upload(image):
    """Returns the real path of a file inside ComfyUI's input, output or temp folder."""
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
    except (OSError, ValueError):
        raise _Failure("file_not_found") from None
    return path


def _upload_name(image):
    """The selected name without its folder; never the name of a link's target."""
    return os.path.basename(folder_paths.annotated_filepath(image)[0])


def _read_bounded(path):
    """At most the decoder's byte limit of a path that was already checked."""
    try:
        with open(path, "rb") as stream:
            data = stream.read(MAX_IMAGE_BYTES + 1)
    except (OSError, ValueError):
        raise _Failure("file_not_found") from None
    if len(data) > MAX_IMAGE_BYTES:
        raise _Failure("too_large")
    return data


def _read_upload(image):
    return _read_bounded(_find_upload(image))


def _has_utf8_name(name):
    try:
        name.encode("utf-8")
    except UnicodeEncodeError:
        return False  # as the filename output it would break a later node
    return True


def _name_key(name):
    """By name without regard to case, with runs of digits compared by value; ties by the exact name."""
    parts = re.split(r"([0-9]+)", name)  # digits stand at the odd places, so like compares with like
    return [int(part) if index % 2 else part.casefold() for index, part in enumerate(parts)], name


def _choose(order, names, used, last):
    """Returns the next name and the names used in this round."""
    if order == "sequential":
        later = names if last is None else [name for name in names if _name_key(name) > _name_key(last)]
        return min(later or names, key=_name_key), used
    used = used.intersection(names)  # a deleted file leaves the round
    unused = [name for name in names if name not in used]
    if not unused:
        used = set()
        unused = [name for name in names if name != last] or names  # no image twice in a row
    chosen = _RANDOM.choice(unused)
    used.add(chosen)
    return chosen, used


class AdvancedImageLoader:
    # Progress of the folder mode, in memory only: key (node id, folder, order, restart number), value
    # (names used in this round, last name). It starts over when ComfyUI restarts.
    _progress = OrderedDict()
    _progress_lock = threading.Lock()

    @classmethod
    def clear_state(cls):
        with cls._progress_lock:
            cls._progress.clear()

    @classmethod
    def INPUT_TYPES(cls):
        # Guard: saved workflows restore widget values by position, so append a later input (such as a
        # URL) as the last optional one; anywhere else it shifts saved values. The frontend adds its
        # upload button after all inputs and saves the text "image" for it, so a workflow saved before the
        # folder inputs puts that text into folder_path: keep folder_path free text and first of the three,
        # and ignore it unless its own mode is selected.
        # The upload button appears only when image stays in required.
        return {
            "required": {
                "input_mode": (
                    list(INPUT_MODES),
                    {
                        "default": INPUT_MODES[0],
                        "tooltip": (
                            "Where the image comes from. upload: the file selected in image. "
                            "base64: the text in base64_text. folder: the next image in folder_path. "
                            "The inputs of the other modes are ignored."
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
                "folder_path": (
                    "STRING",
                    {
                        "default": "",
                        "multiline": False,
                        "tooltip": (
                            "Folder with images, used when input_mode is folder: a name below the ComfyUI input "
                            "folder, such as cats or cats/2026 [output], or a folder inside input, output, temp "
                            "or a folder listed in image_folders.txt or TEXT_PROCESSOR_IMAGE_FOLDERS. Subfolders "
                            "are not searched."
                        ),
                    },
                ),
                "folder_order": (
                    list(FOLDER_ORDERS),
                    {
                        "default": FOLDER_ORDERS[0],
                        "tooltip": (
                            "random: every image once, in random order, before any comes again. sequential: by "
                            "file name, with numbers by value."
                        ),
                    },
                ),
                "folder_restart": (
                    "INT",
                    {
                        "default": 0,
                        "min": 0,
                        "max": MAX_FOLDER_RESTART,
                        "tooltip": "Change this number to start the folder over.",
                    },
                ),
            },
            "hidden": {"unique_id": "UNIQUE_ID"},
        }

    RETURN_TYPES = ("IMAGE", "MASK", "INT", "INT", "BOOLEAN", "STRING", "STRING")
    RETURN_NAMES = ("image", "mask", "width", "height", "loaded", "status", "filename")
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
        "ok, empty, file_not_found, invalid_base64, too_large, invalid_image, pixel_limit, folder_not_found, "
        "no_images or error.",
        "Name of the image file without its folder, in upload and folder mode; empty when no file was found.",
    )
    FUNCTION = "load_image"
    CATEGORY = "ComfyUI Text Processor/Image"
    DESCRIPTION = (
        "Loads an image from an uploaded file, from base64 or data-URI text, or one after another from a folder "
        "into IMAGE and MASK outputs, with strict validation and size limits. On failure it warns in the "
        "terminal and outputs no image or a placeholder, and never stops the workflow."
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
    # IMPORTANT: name every input, the hidden one included, each with a default. ComfyUI passes all of them;
    # one that is missing here raises inside ComfyUI, which then runs the node every time in every mode.
    def IS_CHANGED(cls, input_mode=None, image=None, base64_text=None, on_failure=None, folder_path=None,
                   folder_order=None, folder_restart=None, unique_id=None):
        if input_mode == "base64":
            return "base64"  # the text is part of Core's own cache key
        # folder mode loads the next image on every prompt. Core passes None for a linked input, whose value
        # is unknown here. NaN never equals itself, so the node then runs every time.
        if input_mode == "folder" or input_mode is None or image is None:
            # CRITICAL: a new float each time, never math.nan: ComfyUI compares these inside containers, where
            # one and the same object counts as equal, and the node would be served from the cache.
            return float("nan")
        try:
            return hashlib.sha256(_read_upload(image)).hexdigest()
        except _Failure as failure:
            return failure.status
        except Exception:
            return float("nan")

    @classmethod
    def _next_in_folder(cls, folder_path, folder_order, folder_restart, unique_id):
        """Returns the name of the next image of the folder and the real path to open."""
        if folder_path is None or (isinstance(folder_path, str) and not folder_path.strip()):
            raise _Failure("empty")
        if folder_order not in FOLDER_ORDERS:
            raise _Failure("error")
        restart = int(folder_restart)
        # One set of allowed folders for both checks of this run.
        allowed = AllowedFolders()
        try:
            folder = resolve_folder(folder_path, allowed=allowed)
            # Guard: listing can fail half way on a network share; both failures give the same answer and
            # leave the progress alone, so a short outage does not start the round again.
            with os.scandir(folder) as entries:
                names = [entry.name for entry in entries if _is_listed(entry) and _has_utf8_name(entry.name)]
        except (FolderRefused, OSError):
            raise _Failure("folder_not_found") from None
        if not names:
            raise _Failure("no_images")

        key = (str(unique_id), folder, folder_order, restart)
        # CRITICAL: the lock covers only reading, choosing and marking. Listing, path checks and decoding stay
        # outside, or one folder that does not answer would block every loader.
        with cls._progress_lock:
            used, last = cls._progress.get(key, (set(), None))
            name, used = _choose(folder_order, names, used, last)
            # An image counts as used when chosen, so a broken file comes once per round and blocks nothing.
            cls._progress[key] = (used, name)
            cls._progress.move_to_end(key)
            while len(cls._progress) > _MAX_PROGRESS:
                cls._progress.popitem(last=False)

        try:
            # CRITICAL: open the path this returns, not the listed one: a link could change in between.
            return name, resolve_file(os.path.join(folder, name), allowed=allowed)
        except FolderRefused:
            raise _Failure("file_not_found") from None

    def load_image(self, input_mode="upload", image=NO_FILE, base64_text="", on_failure="skip",
                   folder_path="", folder_order=FOLDER_ORDERS[0], folder_restart=0, unique_id=None):
        # Type check first so an odd value cannot raise inside the comparison.
        placeholder = isinstance(on_failure, str) and on_failure == "placeholder"
        mode = input_mode if isinstance(input_mode, str) else "upload"
        filename = ""
        # Guard: this node must never raise. ComfyUI ends the whole prompt when a node raises, so every
        # Exception becomes the on_failure result plus one static warning. BaseException subclasses
        # outside Exception (KeyboardInterrupt, SystemExit) still propagate.
        try:
            if mode == "base64":
                data = _decode_bytes(_payload_from_text(base64_text))
            else:
                if mode == "folder":
                    filename, path = self._next_in_folder(folder_path, folder_order, folder_restart, unique_id)
                else:
                    path = _find_upload(image)
                    filename = _upload_name(image)
                data = _read_bounded(path)
            rgb, mask = _pixels_from_bytes(data)
            image_tensor = torch.from_numpy(np.ascontiguousarray(rgb, dtype=np.float32)).unsqueeze(0)
            mask_tensor = torch.from_numpy(np.ascontiguousarray(mask, dtype=np.float32)).unsqueeze(0)
            height, width = int(image_tensor.shape[1]), int(image_tensor.shape[2])
            return (image_tensor, mask_tensor, width, height, True, "ok", filename)
        except _Failure as failure:
            status = failure.status
        except Exception:
            status = "error"
        if status == "file_not_found":
            filename = ""  # refused or gone: there is no file to name
        logger.warning(_WARNINGS[status])
        return (*_failure_result(status, placeholder), filename)


NODE_CLASS_MAPPINGS = {
    "TP_AdvancedImageLoader": AdvancedImageLoader,
}

NODE_DISPLAY_NAME_MAPPINGS = {
    "TP_AdvancedImageLoader": "Advanced Image Loader",
}
