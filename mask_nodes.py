import logging
import os
import numpy as np
import torch
from PIL import Image, ImageOps
import folder_paths

try:
    from .image_folders import FolderRefused, resolve_file
except ImportError:
    # IMPORTANT: retain direct-module discovery for the repository's unittest lane.
    from image_folders import FolderRefused, resolve_file


logger = logging.getLogger(__name__)

EMPTY_MASK_WARNING = "[Save Mask] mask input is empty; nothing was saved."
SUPPORTED_MASK_IMAGE_EXTENSIONS = {'.png', '.jpg', '.jpeg', '.bmp', '.webp', '.tiff'}


def _walk_input_images(input_dir):
    files = []
    if not os.path.exists(input_dir):
        return files

    for root, _dirs, filenames in os.walk(input_dir):
        for filename in filenames:
            if os.path.splitext(filename)[1].lower() in SUPPORTED_MASK_IMAGE_EXTENSIONS:
                filepath = os.path.join(root, filename)
                rel_path = os.path.relpath(filepath, input_dir)
                files.append(rel_path.replace("\\", "/"))
    return files


def _filter_by_supported_extension(files):
    return [
        file
        for file in files
        if os.path.splitext(file)[1].lower() in SUPPORTED_MASK_IMAGE_EXTENSIONS
    ]


def _list_input_images(input_dir):
    try:
        files = folder_paths.get_filename_list("input")
        # IMPORTANT: keep the fallback path; older ComfyUI stubs may not expose MIME filtering.
        content_filter = getattr(folder_paths, "filter_files_content_types", None)
        if callable(content_filter):
            return content_filter(files, ["image"])
        return _filter_by_supported_extension(files)
    except (KeyError, AttributeError):
        return _walk_input_images(input_dir)

class TP_SaveMask:
    def __init__(self):
        self.output_dir = folder_paths.get_output_directory()
        self.type = "output"
        self.prefix_append = ""

    @classmethod
    def INPUT_TYPES(s):
        return {
            "required": {
                "mask": (
                    "MASK",
                    {"tooltip": "Mask batch to save and pass through unchanged."},
                ),
                "filename_prefix": ("STRING", {
                    "default": "Mask_Output",
                    "tooltip": "Base filename used for numbered PNG mask outputs.",
                }),
            },
            "optional": {
                "on_empty_mask": (
                    ["skip", "error"],
                    {
                        "default": "skip",
                        "tooltip": (
                            "What to do when the mask input is empty (no mask from upstream, for example "
                            "Base64 to Image set to skip). skip: save nothing and print a terminal warning, "
                            "without stopping the workflow. error: stop with an error."
                        ),
                    },
                ),
            },
        }

    RETURN_TYPES = ("MASK",)
    RETURN_NAMES = ("mask",)
    FUNCTION = "save_mask"
    OUTPUT_NODE = True
    CATEGORY = "ComfyUI Text Processor/Image"
    DESCRIPTION = "Writes MASK tensors to the ComfyUI output directory as PNG files."
    SEARCH_ALIASES = ["save mask", "mask output", "export mask", "write mask"]
    OUTPUT_TOOLTIPS = ("Saved mask tensor passthrough.",)

    def save_mask(self, mask, filename_prefix="Mask_Output", on_empty_mask="skip"):
        # Guard: this must stay the first statement and must test `mask is None` only. Core passes an
        # upstream None straight into this input, and the next line would raise on it and stop the
        # whole prompt. Widening the test to malformed tensors would hide upstream bugs. The keyword
        # default must equal the widget default, because prompts saved before this input existed do not
        # carry it.
        if mask is None and isinstance(on_empty_mask, str) and on_empty_mask == "skip":
            logger.warning(EMPTY_MASK_WARNING)
            return {"ui": {"images": []}, "result": (None,)}
        mask_batch = mask.unsqueeze(0) if mask.dim() == 2 else mask
        full_output_folder, filename, counter, subfolder, filename_prefix = \
            folder_paths.get_save_image_path(filename_prefix, self.output_dir, mask_batch.shape[2], mask_batch.shape[1])
        
        results = list()
        for batch_number, single_mask in enumerate(mask_batch):
            i = 255. * single_mask.detach().to(device="cpu", dtype=torch.float32).numpy()
            img = Image.fromarray(np.clip(i, 0, 255).astype(np.uint8))
            
            file = f"{filename}_{counter:05}_.png"
            img.save(os.path.join(full_output_folder, file))
            results.append({
                "filename": file,
                "subfolder": subfolder,
                "type": self.type
            })
            counter += 1
        
        return {"ui": {"images": results}, "result": (mask,)}

class TP_LoadMask:
    @classmethod
    def INPUT_TYPES(s):
        input_dir = folder_paths.get_input_directory()
        files = _list_input_images(input_dir)
        
        return {
            "required": {
                "image": (
                    sorted(files),
                    {
                        "image_upload": True,
                        "tooltip": "Image from ComfyUI's input directory to convert into a grayscale mask.",
                    },
                )
            },
        }

    CATEGORY = "ComfyUI Text Processor/Image"
    RETURN_TYPES = ("MASK", )
    FUNCTION = "load_mask"
    DESCRIPTION = "Loads an image from the ComfyUI input directory and converts it to a MASK."
    SEARCH_ALIASES = ["load mask", "import mask", "open mask", "image to mask", "alpha mask"]
    OUTPUT_TOOLTIPS = ("Loaded grayscale mask tensor.",)

    @classmethod
    def VALIDATE_INPUTS(s, image):
        try:
            resolve_file(image)
        except FolderRefused:
            return f"Invalid mask image file: {image}"
        return True

    def load_mask(self, image):
        try:
            # CRITICAL: resolve_file, not folder_paths.get_annotated_filepath: the oldest supported Core does
            # not keep that result inside its folder, and a workflow chooses this text.
            with Image.open(resolve_file(image)) as opened_image:
                i = ImageOps.exif_transpose(opened_image)

                if i.mode != 'L':
                    i = i.convert('L')

                image_array = np.array(i).astype(np.float32) / 255.0
        except (FolderRefused, OSError):
            # One text for refused, missing and unreadable files; Pillow's own would hold the resolved path.
            raise ValueError(f"Invalid mask image file: {image}") from None
        mask = torch.from_numpy(image_array)
        mask = mask.unsqueeze(0)
        
        return (mask, )

NODE_CLASS_MAPPINGS = {
    "TP_SaveMask": TP_SaveMask,
    "TP_LoadMask": TP_LoadMask
}

NODE_DISPLAY_NAME_MAPPINGS = {
    "TP_SaveMask": "Save Mask",
    "TP_LoadMask": "Load Mask"
}
