"""V1 ComfyUI node that selects a MiniMax H3 canvas and an equal-factor first-stage size."""

from __future__ import annotations

import math
from fractions import Fraction


NODE_ID = "TP_H3ResolutionSelector"
DISPLAY_NAME = "MiniMax H3 Resolution Selector"

CANVAS_MULTIPLE = 32
BASE_SHORT_EDGE = 768
MAX_PIXELS = 768 * 1344
MAX_TOKENS_PER_FRAME = 1008
PIXEL_UNIT = 1024 * 1024
FACTOR_MIN = Fraction(11, 10)
FACTOR_MAX = Fraction(4)
TRAINED_FACTORS = (Fraction(2), Fraction(9, 4), Fraction(5, 2), Fraction(4))

# Core Resolution Selector presets, kept as this module's own constants (no Core import).
ASPECT_RATIOS = (
    ("1:1 (Square)", (1, 1)),
    ("2:3 (Portrait Photo)", (2, 3)),
    ("3:2 (Photo)", (3, 2)),
    ("3:4 (Portrait Standard)", (3, 4)),
    ("4:3 (Standard)", (4, 3)),
    ("9:16 (Portrait Widescreen)", (9, 16)),
    ("16:9 (Widescreen)", (16, 9)),
    ("21:9 (Ultrawide)", (21, 9)),
)
ASPECT_RATIO_LABELS = tuple(label for label, _ in ASPECT_RATIOS)
FINAL_CANVASES = ("native", "token_cap")
# Mode names follow the LBH latent upscaler's menu.
STAGE1_MODES = ("scale by multiplier", "target dimensions", "megapixels", "single pass")
FACTOR_POLICIES = ("any", "3d_trained")

SCALE_BY_RANGE = (1.1, 4.0)
TARGET_SIZE_RANGE = (64, 8192)
MEGAPIXEL_RANGE = (0.05, 4.0)

ERROR_ASPECT_RATIO = "invalid_aspect_ratio: a Core Resolution Selector preset label is required"
ERROR_FINAL_CANVAS = "invalid_final_canvas: final_canvas must be native or token_cap"
ERROR_STAGE1_MODE = (
    "invalid_stage1_mode: stage1_mode must be scale by multiplier, target dimensions, "
    "megapixels or single pass"
)
ERROR_SCALE_BY = "invalid_scale_by: a finite scale_by in 1.1..4.0 is required"
ERROR_TARGET_DIMENSIONS = (
    "invalid_target_dimensions: integer target_width and target_height in 64..8192 are required"
)
ERROR_STAGE1_MEGAPIXELS = (
    "invalid_stage1_megapixels: a finite stage1_megapixels in 0.05..4.0 is required"
)
ERROR_FACTOR_POLICY = "invalid_factor_policy: factor_policy must be any or 3d_trained"


def _is_choice(value, options):
    return isinstance(value, str) and value in options


def _is_number_in(value, bounds):
    # Comparison form: nan and inf fail the bounds, and huge ints never reach float().
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and bounds[0] <= value <= bounds[1]
    )


def _is_integer_in(value, bounds):
    return isinstance(value, int) and not isinstance(value, bool) and bounds[0] <= value <= bounds[1]


def _validate(
    aspect_ratio,
    final_canvas,
    stage1_mode,
    scale_by,
    target_width,
    target_height,
    stage1_megapixels,
    factor_policy,
):
    # Input-table order: the first failure raises, so the reported error is deterministic.
    if not _is_choice(aspect_ratio, ASPECT_RATIO_LABELS):
        raise ValueError(ERROR_ASPECT_RATIO)
    if not _is_choice(final_canvas, FINAL_CANVASES):
        raise ValueError(ERROR_FINAL_CANVAS)
    if not _is_choice(stage1_mode, STAGE1_MODES):
        raise ValueError(ERROR_STAGE1_MODE)
    if not _is_number_in(scale_by, SCALE_BY_RANGE):
        raise ValueError(ERROR_SCALE_BY)
    if not (
        _is_integer_in(target_width, TARGET_SIZE_RANGE)
        and _is_integer_in(target_height, TARGET_SIZE_RANGE)
    ):
        raise ValueError(ERROR_TARGET_DIMENSIONS)
    if not _is_number_in(stage1_megapixels, MEGAPIXEL_RANGE):
        raise ValueError(ERROR_STAGE1_MEGAPIXELS)
    if not _is_choice(factor_policy, FACTOR_POLICIES):
        raise ValueError(ERROR_FACTOR_POLICY)


def _native_canvas(ratio_width, ratio_height):
    # IMPORTANT: keep the float operation order and Python round() identical to Core's
    # adapt_canvas; changing either (floor, a coarser grid, another rounding) moves canvases
    # such as 21:9 (1536 x 672) and the pinned eight-preset table in the contract fixture fails.
    ratio = ratio_width / ratio_height
    if ratio >= 1.0:
        nominal_width, nominal_height = BASE_SHORT_EDGE * ratio, BASE_SHORT_EDGE
    else:
        nominal_width, nominal_height = BASE_SHORT_EDGE, BASE_SHORT_EDGE / ratio
    if nominal_width * nominal_height > MAX_PIXELS:
        shrink = math.sqrt(MAX_PIXELS / (nominal_width * nominal_height))
        nominal_width, nominal_height = nominal_width * shrink, nominal_height * shrink
    return (
        max(CANVAS_MULTIPLE, round(nominal_width / CANVAS_MULTIPLE) * CANVAS_MULTIPLE),
        max(CANVAS_MULTIPLE, round(nominal_height / CANVAS_MULTIPLE) * CANVAS_MULTIPLE),
    )


def _token_cap_canvas(width, height):
    # Integer arithmetic only: the largest same-aspect grid whose area stays within the cap.
    grid_width, grid_height = width // CANVAS_MULTIPLE, height // CANVAS_MULTIPLE
    divisor = math.gcd(grid_width, grid_height)
    unit_width, unit_height = grid_width // divisor, grid_height // divisor
    scale = divisor
    while (scale + 1) * (scale + 1) * unit_width * unit_height <= MAX_TOKENS_PER_FRAME:
        scale += 1
    return CANVAS_MULTIPLE * scale * unit_width, CANVAS_MULTIPLE * scale * unit_height


def _candidates(width, height):
    """Equal-factor stage-1 sizes on the 32-pixel grid; factor 1 is never a candidate."""
    grid_width, grid_height = width // CANVAS_MULTIPLE, height // CANVAS_MULTIPLE
    divisor = math.gcd(grid_width, grid_height)
    menu = []
    for step in range(1, divisor):
        factor = Fraction(divisor, step)
        if FACTOR_MIN <= factor <= FACTOR_MAX:
            menu.append(
                (
                    factor,
                    grid_width * step // divisor * CANVAS_MULTIPLE,
                    grid_height * step // divisor * CANVAS_MULTIPLE,
                )
            )
    return menu


def _select_stage1(width, height, stage1_mode, scale_by, target_width, target_height,
                   stage1_megapixels, factor_policy):
    menu = _candidates(width, height)
    fallback = False
    if factor_policy == "3d_trained":
        trained = [item for item in menu if item[0] in TRAINED_FACTORS]
        if trained:
            menu = trained
        else:
            fallback = True
    # IMPORTANT: each mode reads only its own input, and inputs are quantized to their 0.01
    # widget step first (otherwise 1.8 breaks the 1.6 / 2.0 tie towards 2.0). The second key
    # element is always the factor, so ties go to the smaller factor.
    if stage1_mode == "scale by multiplier":
        target = Fraction(round(scale_by * 100), 100)

        def key(item):
            return abs(item[0] - target), item[0]

    elif stage1_mode == "target dimensions":

        def key(item):
            return (
                max(
                    abs(Fraction(item[1], target_width) - 1),
                    abs(Fraction(item[2], target_height) - 1),
                ),
                item[0],
            )

    else:
        pixels = Fraction(round(stage1_megapixels * 100), 100) * PIXEL_UNIT

        def key(item):
            return abs(item[1] * item[2] - pixels), item[0]

    _factor, stage_width, stage_height = min(menu, key=key)
    return stage_width, stage_height, fallback


class H3ResolutionSelector:
    DESCRIPTION = (
        "Selects a MiniMax H3 video canvas for a Core aspect preset and an equal-factor "
        "first-stage size for two-pass latent upscaling."
    )
    SEARCH_ALIASES = (
        "h3 resolution selector",
        "minimax h3 resolution",
        "two-pass resolution",
        "latent upscale size",
    )
    RETURN_TYPES = ("INT", "INT", "INT", "INT", "FLOAT", "FLOAT", "INT", "STRING")
    RETURN_NAMES = (
        "width",
        "height",
        "stage1_width",
        "stage1_height",
        "upscale_factor",
        "stage1_scale",
        "tokens_per_frame",
        "info",
    )
    OUTPUT_TOOLTIPS = (
        "Final width in pixels (multiple of 32).",
        "Final height in pixels (multiple of 32).",
        "Stage-1 width in pixels; equals width in single pass.",
        "Stage-1 height in pixels; equals height in single pass.",
        "Final size divided by stage-1 size, equal on both axes; 1.0 in single pass.",
        "Stage-1 size divided by final size (1 / upscale_factor), for low-resolution scale "
        "inputs such as SelfLift lowres_scale.",
        "MiniMax H3 tokens per frame at the final size: (width / 32) x (height / 32).",
        "One-line summary of the selection.",
    )
    FUNCTION = "select_h3_resolution"
    CATEGORY = "ComfyUI Text Processor/Image"

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "aspect_ratio": (
                    list(ASPECT_RATIO_LABELS),
                    {
                        "default": "16:9 (Widescreen)",
                        "tooltip": "Core Resolution Selector preset; the final size is the MiniMax H3 canvas for this ratio.",
                    },
                ),
                "final_canvas": (
                    list(FINAL_CANVASES),
                    {
                        "default": "native",
                        "tooltip": "native: the MiniMax H3 canvas (768 short edge, at most 1008 tokens per frame). token_cap (experimental): the largest canvas with the same aspect and at most 1008 tokens per frame; larger than native only for 1:1, 3:4 and 4:3.",
                    },
                ),
                "stage1_mode": (
                    list(STAGE1_MODES),
                    {
                        "default": "scale by multiplier",
                        "tooltip": "How the stage-1 size is chosen. The first three pick the nearest size that scales width and height equally to the final size (factor 1.1 to 4.0); single pass returns the final size as stage 1.",
                    },
                ),
                "scale_by": (
                    "FLOAT",
                    {
                        "default": 1.5,
                        "min": 1.1,
                        "max": 4.0,
                        "step": 0.01,
                        "tooltip": "Used by scale by multiplier: target upscale factor from stage 1 to the final size.",
                    },
                ),
                "target_width": (
                    "INT",
                    {
                        "default": 896,
                        "min": 64,
                        "max": 8192,
                        "step": 8,
                        "tooltip": "Used by target dimensions: desired stage-1 width; the result is the nearest equal-factor size.",
                    },
                ),
                "target_height": (
                    "INT",
                    {
                        "default": 512,
                        "min": 64,
                        "max": 8192,
                        "step": 8,
                        "tooltip": "Used by target dimensions: desired stage-1 height; the result is the nearest equal-factor size.",
                    },
                ),
                "stage1_megapixels": (
                    "FLOAT",
                    {
                        "default": 0.45,
                        "min": 0.05,
                        "max": 4.0,
                        "step": 0.01,
                        "tooltip": "Used by megapixels: desired stage-1 area in megapixels (1 MP = 1024 x 1024 pixels); this is the stage-1 area, not the final area.",
                    },
                ),
                "factor_policy": (
                    list(FACTOR_POLICIES),
                    {
                        "default": "any",
                        "advanced": True,
                        "tooltip": "Used by the first three modes. any: every equal factor. 3d_trained: only 2, 2.25, 2.5 and 4, the factors the 3D latent upscaler was trained on; when the canvas has none, any is used and info says so.",
                    },
                ),
            }
        }

    def select_h3_resolution(
        self,
        aspect_ratio,
        final_canvas,
        stage1_mode,
        scale_by,
        target_width,
        target_height,
        stage1_megapixels,
        factor_policy,
    ):
        _validate(
            aspect_ratio,
            final_canvas,
            stage1_mode,
            scale_by,
            target_width,
            target_height,
            stage1_megapixels,
            factor_policy,
        )
        ratio_width, ratio_height = dict(ASPECT_RATIOS)[aspect_ratio]
        width, height = _native_canvas(ratio_width, ratio_height)
        if final_canvas == "token_cap":
            width, height = _token_cap_canvas(width, height)
        tokens = (width // CANVAS_MULTIPLE) * (height // CANVAS_MULTIPLE)
        head = (
            f"MiniMax H3 {aspect_ratio}, {final_canvas}: final {width}x{height}, "
            f"{tokens} tokens/frame; "
        )

        if stage1_mode == "single pass":
            return width, height, width, height, 1.0, 1.0, tokens, head + "single pass"

        stage_width, stage_height, fallback = _select_stage1(
            width,
            height,
            stage1_mode,
            scale_by,
            target_width,
            target_height,
            stage1_megapixels,
            factor_policy,
        )
        upscale_factor = width / stage_width
        stage1_scale = stage_width / width
        policy_text = (
            "policy 3d_trained unavailable, nearest factor used"
            if fallback
            else f"policy {factor_policy}"
        )
        info = (
            head
            + f"stage 1 {stage_width}x{stage_height}, x{upscale_factor:.4f}, "
            + f"stage1_scale {stage1_scale:.4f}, {stage1_mode}, {policy_text}"
        )
        return (
            width,
            height,
            stage_width,
            stage_height,
            upscale_factor,
            stage1_scale,
            tokens,
            info,
        )


NODE_CLASS_MAPPINGS = {NODE_ID: H3ResolutionSelector}
NODE_DISPLAY_NAME_MAPPINGS = {NODE_ID: DISPLAY_NAME}
