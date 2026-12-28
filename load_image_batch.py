import glob
import os
import random
from pathlib import Path, PureWindowsPath

import numpy as np
import torch
from PIL import Image, ImageOps, UnidentifiedImageError

try:
    from .image_folders import AllowedFolders, FolderRefused, is_allowed, resolve_folder
except ImportError:
    # IMPORTANT: retain direct-module discovery for the repository's unittest lane.
    from image_folders import AllowedFolders, FolderRefused, is_allowed, resolve_folder


ALLOWED_IMAGE_EXTENSIONS = (".jpeg", ".jpg", ".png", ".tiff", ".gif", ".bmp", ".webp")


def pil_to_tensor(image: Image.Image) -> torch.Tensor:
    array = np.array(image).astype(np.float32) / 255.0
    if array.ndim == 2:
        array = np.expand_dims(array, axis=-1)
    return torch.from_numpy(array).unsqueeze(0)


class LoadImageBatch:
    _incremental_state: dict[str, dict[str, object]] = {}

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "mode": (
                    ["single_image", "incremental_image", "random"],
                    {"tooltip": "Select by fixed index, advance per label, or choose deterministically from seed."},
                ),
                "seed": ("INT", {
                    "default": 0,
                    "min": 0,
                    "max": 0xffffffffffffffff,
                    "tooltip": "Seed used by random mode.",
                }),
                "index": ("INT", {
                    "default": 0,
                    "min": 0,
                    "max": 150000,
                    "step": 1,
                    "tooltip": "Zero-based image index used by single_image mode.",
                }),
                "label": ("STRING", {
                    "default": "Batch 001",
                    "multiline": False,
                    "tooltip": "State key that keeps independent incremental positions for different loaders.",
                }),
                "path": ("STRING", {
                    "default": "",
                    "multiline": False,
                    "tooltip": (
                        "Folder with the images, inside ComfyUI input, output or temp, or inside a folder listed in "
                        "image_folders.txt in this pack's folder or in TEXT_PROCESSOR_IMAGE_FOLDERS."
                    ),
                }),
                "pattern": ("STRING", {
                    "default": "*",
                    "multiline": False,
                    "tooltip": "Safe filename glob applied inside path; traversal and nested paths are rejected.",
                }),
                "allow_RGBA_output": (
                    ["false", "true"],
                    {"tooltip": "Preserve an alpha channel when present instead of returning RGB only."},
                ),
            },
            "optional": {
                "filename_text_extension": (
                    ["true", "false"],
                    {"tooltip": "Include the selected file extension in filename_text."},
                ),
            },
        }

    RETURN_TYPES = ("IMAGE", "STRING")
    RETURN_NAMES = ("image", "filename_text")
    FUNCTION = "load_batch_images"
    CATEGORY = "ComfyUI Text Processor/Image"
    DESCRIPTION = "Loads one image from a directory batch using single, incremental, or seeded-random selection."
    SEARCH_ALIASES = ["load image batch", "batch image loader", "image directory", "load folder images"]
    OUTPUT_TOOLTIPS = ("Loaded image tensor.", "Selected filename text.")

    @classmethod
    # IMPORTANT: name every input, each with a default, and do not use **kwargs. ComfyUI passes all of them; one
    # that is missing here raises inside ComfyUI, which then runs the node on every prompt in every mode.
    def IS_CHANGED(cls, mode=None, seed=None, index=None, label=None, path=None, pattern=None,
                   allow_RGBA_output=None, filename_text_extension=None):
        # incremental_image must run on every prompt to move on; None is a linked mode, so it may be that one.
        if mode is None or mode == "incremental_image":
            # CRITICAL: a new float each time, never math.nan. ComfyUI compares these inside containers, where one
            # and the same object counts as equal, and the node would then be served from the cache.
            return float("nan")
        return ""

    @classmethod
    # IMPORTANT: do not add **kwargs; ComfyUI treats it as claiming every input
    # and skips default validation.
    def VALIDATE_INPUTS(cls, path, pattern="*", index=0, mode="single_image"):
        # ComfyUI passes None for a linked input. load_batch_images runs the same checks on the real values.
        if path is None or pattern is None:
            return True
        try:
            _folder, image_paths = cls._list_image_paths(str(path), str(pattern))
            if str(mode) == "single_image" and index is not None:
                selected_index = int(index)
                if selected_index < 0 or selected_index >= len(image_paths):
                    return f"Invalid image index {selected_index}; valid range is 0..{len(image_paths) - 1}."
            return True
        except (TypeError, ValueError) as exc:
            return str(exc)

    @classmethod
    def clear_state(cls):
        cls._incremental_state.clear()

    @staticmethod
    def _validate_pattern(pattern: str) -> str:
        pattern = pattern or "*"
        normalized = pattern.replace("\\", "/")
        parts = [part for part in normalized.split("/") if part]
        windows_path = PureWindowsPath(pattern)
        # CRITICAL: pattern is workflow-controlled; keep glob expansion inside the selected directory.
        if normalized.startswith("/") or normalized.startswith("//") or windows_path.drive or ".." in parts:
            raise ValueError(f"Unsafe image pattern: {pattern!r}")
        return pattern

    @staticmethod
    def _list_image_paths(directory_path: str, pattern: str) -> tuple[str, list[Path]]:
        """Returns the resolved folder and the images that match inside the allowed folders."""
        # One set of allowed folders for the whole listing, so their real forms are computed once.
        allowed = AllowedFolders()
        try:
            folder = resolve_folder(directory_path, working_directory=True, allowed=allowed)
        except FolderRefused:
            # IMPORTANT: one text for refused and missing, with the workflow's own text and never a resolved
            # path, so a caller cannot learn what exists outside the allowed folders.
            raise ValueError(
                "Load Image Batch path does not exist or is not a directory, or is outside the allowed folders: "
                "ComfyUI input, output and temp, and the folders listed in image_folders.txt or "
                f"TEXT_PROCESSOR_IMAGE_FOLDERS. Path: {directory_path!r}"
            ) from None

        pattern = LoadImageBatch._validate_pattern(pattern)
        glob_pattern = os.path.join(glob.escape(folder), pattern)
        paths = []
        for file_name in glob.glob(glob_pattern, recursive=True):
            path = Path(file_name)
            if path.is_file() and path.suffix.lower() in ALLOWED_IMAGE_EXTENSIONS:
                resolved = path.resolve()
                # CRITICAL: check every match. A link inside the folder, or a pattern part that Windows
                # shortens such as ".. ", leads out although the folder and the pattern passed.
                if is_allowed(resolved, allowed=allowed):
                    paths.append(resolved)

        paths.sort(key=lambda path: str(path).casefold())
        if not paths:
            raise ValueError(
                f"No images found in {directory_path!r} matching pattern {pattern!r}. "
                f"Allowed extensions: {', '.join(ALLOWED_IMAGE_EXTENSIONS)}"
            )
        return folder, paths

    @classmethod
    def _next_incremental_index(cls, label: str, folder: str, pattern: str, count: int) -> int:
        key = str(label)
        signature = (folder, pattern)
        state = cls._incremental_state.get(key)
        if state is None or state.get("signature") != signature:
            index = 0
        else:
            index = int(state.get("next_index", 0))

        if index >= count:
            index = 0

        cls._incremental_state[key] = {
            "signature": signature,
            "next_index": (index + 1) % count,
        }
        return index

    @staticmethod
    def _choose_index(mode: str, index: int, seed: int, image_paths: list[Path], label: str, path: str, pattern: str) -> int:
        if mode == "single_image":
            if index < 0 or index >= len(image_paths):
                raise ValueError(f"Invalid image index {index}; valid range is 0..{len(image_paths) - 1}.")
            return index

        if mode == "incremental_image":
            return LoadImageBatch._next_incremental_index(label, path, pattern, len(image_paths))

        if mode == "random":
            rng = random.Random(seed)
            return rng.randrange(len(image_paths))

        raise ValueError(f"Unknown Load Image Batch mode: {mode}")

    @staticmethod
    def _load_image(path: Path, allow_rgba_output: bool) -> Image.Image:
        try:
            with Image.open(path) as image:
                image = ImageOps.exif_transpose(image)
                if allow_rgba_output:
                    if image.mode not in {"RGB", "RGBA"}:
                        image = image.convert("RGBA" if "A" in image.getbands() else "RGB")
                else:
                    image = image.convert("RGB")
                return image.copy()
        except (OSError, UnidentifiedImageError) as exc:
            # IMPORTANT: Pillow's message holds the resolved path; do not chain or repeat it.
            raise ValueError(f"Failed to load image {path.name!r}: {type(exc).__name__}") from None

    def load_batch_images(
        self,
        path,
        pattern="*",
        index=0,
        mode="single_image",
        seed=0,
        label="Batch 001",
        allow_RGBA_output="false",
        filename_text_extension="true",
    ):
        folder, image_paths = self._list_image_paths(str(path), str(pattern))
        chosen_index = self._choose_index(
            mode=str(mode),
            index=int(index),
            seed=int(seed),
            image_paths=image_paths,
            label=str(label),
            path=folder,
            pattern=str(pattern),
        )
        chosen_path = image_paths[chosen_index]
        image = self._load_image(chosen_path, allow_rgba_output=(allow_RGBA_output == "true"))
        filename = chosen_path.name if filename_text_extension == "true" else chosen_path.stem
        return (pil_to_tensor(image), filename)


NODE_CLASS_MAPPINGS = {
    # IMPORTANT: keep the node id distinct from WAS Suite's "Load Image Batch" id to avoid ComfyUI registration collisions.
    "LoadImageBatch": LoadImageBatch,
}

NODE_DISPLAY_NAME_MAPPINGS = {
    "LoadImageBatch": "Load Image Batch",
}
