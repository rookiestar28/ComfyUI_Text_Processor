import logging

import numpy as np
import torch
import torchvision.transforms.functional as F
from PIL import Image, ImageFilter
from torchvision.transforms import InterpolationMode

logger = logging.getLogger(__name__)

EMPTY_IMAGE_WARNING = "[Image Cropper] image input is empty; crop skipped and no image was output."

NODE_CLASS_MAPPINGS = {}
NODE_DISPLAY_NAME_MAPPINGS = {}

def register_node(identifier: str, display_name: str):
    def decorator(cls):
        NODE_CLASS_MAPPINGS[identifier] = cls
        NODE_DISPLAY_NAME_MAPPINGS[identifier] = display_name
        return cls
    return decorator


def tensor2pil(image: torch.Tensor) -> Image.Image:
    tensor = image.detach()
    if tensor.ndim == 4 and tensor.shape[0] == 1:
        tensor = tensor[0]
    array = np.clip(
        255.0 * tensor.to(device="cpu", dtype=torch.float32).numpy(), 0, 255
    ).astype(np.uint8)
    if array.ndim == 3 and array.shape[-1] == 1:
        array = array[:, :, 0]
    return Image.fromarray(array)

def pil2tensor(image: Image.Image) -> torch.Tensor:
    array = np.array(image).astype(np.float32) / 255.0
    if array.ndim == 2:
        array = np.expand_dims(array, axis=-1)
    return torch.from_numpy(array).unsqueeze(0)

def get_mask_center(mask: Image.Image):
    """計算 Mask 的重心座標 (x, y)"""
    mask = mask.convert("L")
    mask = mask.filter(ImageFilter.GaussianBlur(radius=5))
    bbox = mask.getbbox()
    if bbox:
        return (bbox[0] + (bbox[2] - bbox[0]) // 2, bbox[1] + (bbox[3] - bbox[1]) // 2)
    return (mask.width // 2, mask.height // 2)

@register_node("ImageCropper", "Image Cropper")
class _:
    CATEGORY = "ComfyUI Text Processor/Image"
    DESCRIPTION = "Crops and optionally rescales image batches by side length, aspect ratio, alignment, and mask center."
    SEARCH_ALIASES = ["image cropper", "crop image", "mask crop", "resize crop", "aspect crop"]
    OUTPUT_TOOLTIPS = ("Cropped image batch, or no image when the input was empty and on_empty_image is skip.",)
    INPUT_TYPES = lambda: {
        "required": {
            "image": (
                "IMAGE",
                {"tooltip": "Image batch to crop and optionally rescale."},
            ),
            
            "enable_fixed_crop": ("BOOLEAN", {
                "default": False,
                "tooltip": "Derive the crop from a fixed side length before applying the aspect ratio.",
            }),
            
            "fixed_crop_side": (
                ["shortest", "longest", "width", "height"],
                {"tooltip": "Image dimension that fixed_crop_length controls."},
            ),
            "fixed_crop_length": ("INT", {
                "default": 512,
                "min": 1,
                "max": 99999,
                "step": 1,
                "tooltip": "Target length used when enable_fixed_crop is on.",
            }),
            
            "aspect_ratio": (
                ["1:1", "3:2", "4:3", "16:9", "2:3", "3:4", "9:16", "custom", "original"],
                {"tooltip": "Aspect ratio of the crop rectangle; custom uses the proportional values."},
            ),
            "proportional_width": ("INT", {
                "default": 1,
                "min": 1,
                "max": 999999,
                "step": 1,
                "tooltip": "Width component used when aspect_ratio is custom.",
            }),
            "proportional_height": ("INT", {
                "default": 1,
                "min": 1,
                "max": 999999,
                "step": 1,
                "tooltip": "Height component used when aspect_ratio is custom.",
            }),
            
            "alignment": (
                ["center", "top-left", "top-right", "bottom-left", "bottom-right"],
                {"tooltip": "Base placement of the crop rectangle when no mask center is used."},
            ),
            "offset_x": ("INT", {
                "default": 0,
                "min": -99999,
                "max": 99999,
                "step": 1,
                "tooltip": "Horizontal pixel offset applied to the crop center.",
            }),
            "offset_y": ("INT", {
                "default": 0,
                "min": -99999,
                "max": 99999,
                "step": 1,
                "tooltip": "Vertical pixel offset applied to the crop center.",
            }),
            
            "scale_to_side": (
                ["None", "longest", "shortest", "width", "height"],
                {"tooltip": "Optional crop dimension to resize to scale_to_length after cropping."},
            ),
            "scale_to_length": ("INT", {
                "default": 1024,
                "min": 1,
                "max": 999999,
                "step": 1,
                "tooltip": "Output length used by the selected scale_to_side policy.",
            }),
            "interpolation_mode": (
                ["bicubic", "bilinear", "nearest", "nearest exact"],
                {"tooltip": "Sampling method used only when the cropped image is resized."},
            ),
        },
        "optional": {
            "mask": (
                "MASK",
                {"tooltip": "Optional mask whose nonzero bounding-box center guides crop placement."},
            ),
            "on_empty_image": (
                ["skip", "error"],
                {
                    "default": "skip",
                    "tooltip": (
                        "What to do when the image input is empty (no image from upstream, for example "
                        "Base64 to Image set to skip). skip: output no image and print a terminal warning, "
                        "without stopping the workflow. error: stop with an error."
                    ),
                },
            ),
        }
    }
    RETURN_TYPES = ("IMAGE",)
    FUNCTION = "execute"

    def execute(self, image, enable_fixed_crop, fixed_crop_side, fixed_crop_length,
                aspect_ratio, proportional_width, proportional_height,
                alignment, offset_x, offset_y,
                scale_to_side, scale_to_length, interpolation_mode, mask=None, on_empty_image="skip"):

        # Guard: this must stay the first statement and must test `image is None` only. Core passes an
        # upstream None straight into this input; any earlier use of the other inputs could stop the
        # prompt again. Widening the test to malformed tensors would hide upstream bugs, and returning
        # an ExecutionBlocker or a placeholder image would block or condition consumers that already
        # skip None. The keyword default must equal the widget default, because prompts saved before
        # this input existed do not carry it.
        if image is None and isinstance(on_empty_image, str) and on_empty_image == "skip":
            logger.warning(EMPTY_IMAGE_WARNING)
            return (None,)

        if len(image) == 0:
            return (image,)

        interp_mode = interpolation_mode.upper().replace(" ", "_")
        interp_mode = getattr(InterpolationMode, interp_mode)

        ret_images = []
        
        if mask is not None:
            if mask.dim() == 2: mask = mask.unsqueeze(0)
            if mask.shape[0] == 1 and len(image) > 1: mask = mask.repeat(len(image), 1, 1)
        
        for i in range(len(image)):
            source_img_pil = tensor2pil(image[i])
            orig_w, orig_h = source_img_pil.size

            crop_target_w = orig_w
            crop_target_h = orig_h

            if enable_fixed_crop:
                if fixed_crop_side == 'width':
                    crop_target_w = fixed_crop_length
                elif fixed_crop_side == 'height':
                    crop_target_h = fixed_crop_length
                elif fixed_crop_side == 'shortest':
                    if orig_w <= orig_h: crop_target_w = fixed_crop_length
                    else:                crop_target_h = fixed_crop_length
                elif fixed_crop_side == 'longest':
                    if orig_w >= orig_h: crop_target_w = fixed_crop_length
                    else:                crop_target_h = fixed_crop_length
            else:
                if aspect_ratio == 'custom':
                    ratio = proportional_width / proportional_height
                elif aspect_ratio == 'original':
                    ratio = orig_w / orig_h
                else:
                    s = aspect_ratio.split(":")
                    ratio = int(s[0]) / int(s[1])
                
                orig_ratio = orig_w / orig_h
                if orig_ratio > ratio: 
                    crop_target_h = orig_h
                    crop_target_w = int(orig_h * ratio)
                else: 
                    crop_target_w = orig_w
                    crop_target_h = int(orig_w / ratio)

            crop_target_w = max(1, min(crop_target_w, orig_w))
            crop_target_h = max(1, min(crop_target_h, orig_h))

            if mask is not None and i < len(mask):
                mask_array = np.clip(
                    mask[i].detach().to(device="cpu", dtype=torch.float32).numpy() * 255.0,
                    0,
                    255,
                ).astype(np.uint8)
                mask_pil = Image.fromarray(mask_array, mode='L')
                center_x, center_y = get_mask_center(mask_pil)
            else:
                center_x, center_y = orig_w // 2, orig_h // 2

            if alignment == 'top-left':
                base_x, base_y = 0 + crop_target_w // 2, 0 + crop_target_h // 2
            elif alignment == 'top-right':
                base_x, base_y = orig_w - crop_target_w // 2, 0 + crop_target_h // 2
            elif alignment == 'bottom-left':
                base_x, base_y = 0 + crop_target_w // 2, orig_h - crop_target_h // 2
            elif alignment == 'bottom-right':
                base_x, base_y = orig_w - crop_target_w // 2, orig_h - crop_target_h // 2
            else: # center
                base_x, base_y = center_x, center_y

            final_center_x = base_x + offset_x
            final_center_y = base_y + offset_y

            crop_x = final_center_x - crop_target_w // 2
            crop_y = final_center_y - crop_target_h // 2

            if crop_x < 0: crop_x = 0
            if crop_y < 0: crop_y = 0
            if crop_x + crop_target_w > orig_w: crop_x = orig_w - crop_target_w
            if crop_y + crop_target_h > orig_h: crop_y = orig_h - crop_target_h

            cropped_img = source_img_pil.crop((crop_x, crop_y, crop_x + crop_target_w, crop_y + crop_target_h))

            final_img = cropped_img
            if scale_to_side != 'None':
                current_w, current_h = final_img.size
                resize_w, resize_h = current_w, current_h
                current_ratio = current_w / current_h

                if scale_to_side == 'width':
                    resize_w = scale_to_length
                    resize_h = int(resize_w / current_ratio)
                elif scale_to_side == 'height':
                    resize_h = scale_to_length
                    resize_w = int(resize_h * current_ratio)
                elif scale_to_side == 'longest':
                    if current_w >= current_h:
                        resize_w = scale_to_length
                        resize_h = int(resize_w / current_ratio)
                    else:
                        resize_h = scale_to_length
                        resize_w = int(resize_h * current_ratio)
                elif scale_to_side == 'shortest':
                    if current_w <= current_h:
                        resize_w = scale_to_length
                        resize_h = int(resize_w / current_ratio)
                    else:
                        resize_h = scale_to_length
                        resize_w = int(resize_h * current_ratio)

                resize_w = max(1, resize_w)
                resize_h = max(1, resize_h)

                tensor_crop = pil2tensor(final_img)
                tensor_crop = tensor_crop.permute(0, 3, 1, 2)
                tensor_resized = F.resize(
                    tensor_crop, 
                    [resize_h, resize_w], 
                    interpolation=interp_mode, 
                    antialias=True
                )
                tensor_resized = tensor_resized.permute(0, 2, 3, 1)
                ret_images.append(tensor_resized)
            else:
                ret_images.append(pil2tensor(final_img))

        if len(ret_images) > 1:
             return (torch.cat(ret_images, dim=0),)
        return (ret_images[0],)
