import os
import json
import logging
import re
import numpy as np
import torch
from dataclasses import dataclass
from PIL import Image
from PIL.PngImagePlugin import PngInfo
from datetime import datetime
from importlib import import_module
from typing import Any, Callable
import folder_paths

logger = logging.getLogger(__name__)

EMPTY_IMAGE_WARNING = "[Advanced Image Saver] images input is empty; nothing was saved."

# CRITICAL: keep this sentinel defined; clean CI/hosts may omit the optional predictor.
convert_v2_5_from_siglip: Callable[..., tuple[Any, Any]] | None = None
try:
    from aesthetic_predictor_v2_5 import convert_v2_5_from_siglip as _convert_v2_5_from_siglip
    convert_v2_5_from_siglip = _convert_v2_5_from_siglip
    AESTHETIC_AVAILABLE = True
except ImportError:
    AESTHETIC_AVAILABLE = False
    print("[AdvancedImageSaver] Warning: aesthetic_predictor_v2_5 module not found.")
    print("[AdvancedImageSaver] To enable aesthetic scoring, run: pip install aesthetic-predictor-v2-5")


@dataclass
class AestheticScoreResult:
    value: float | None = None
    error: str = ""


class AdvancedImageSaver:
    def __init__(self):
        self.output_dir = folder_paths.get_output_directory()
        self.type = 'output'
        self.prefix_append = ""
        
        self.predictor_model = None
        self.predictor_preprocessor = None
        self.aesthetic_status = "unloaded"
        self.aesthetic_last_error = ""
        self.aesthetic_device = "unloaded"
        self.aesthetic_dtype = "unloaded"
        self.aesthetic_precision = "auto"

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "images": (
                    "IMAGE",
                    {"tooltip": "Image batch to save and optionally filter by aesthetic score."},
                ),
                "output_path": ("STRING", {
                    "default": '[time(%Y-%m-%d)]',
                    "multiline": False,
                    "tooltip": "Output subfolder inside the ComfyUI output folder; supports time tokens.",
                }),
                # Guard: retired and ignored, but this slot must keep its name, position and both choices.
                # Saved workflows restore widget values by position, so deleting or moving it shifts every
                # later value (prefix, format, quality, ...), and dropping "true" makes old prompts fail
                # validation. Never let its value select a path again.
                "allow_absolute_output_path": (
                    ["false", "true"],
                    {
                        "hidden": True,
                        "tooltip": (
                            "Retired and ignored. Files are always saved inside the ComfyUI output folder."
                        ),
                    },
                ),
                "filename_prefix": ("STRING", {
                    "default": "ComfyUI",
                    "tooltip": "Base name placed before the generated file number.",
                }),
                "filename_delimiter": ("STRING", {
                    "default":"_",
                    "tooltip": "Text inserted between the filename prefix and generated number.",
                }),
                "filename_number_padding": ("INT", {
                    "default":4,
                    "min":1,
                    "max":9,
                    "step":1,
                    "tooltip": "Minimum digit width used for generated file numbers.",
                }),
                "filename_number_start": (
                    ["false", "true"],
                    {"tooltip": "Place the generated number before the prefix instead of after it."},
                ),
                "extension": (
                    ['png', 'jpg', 'jpeg', 'webp', 'bmp', 'tiff'],
                    {"tooltip": "Image file format used for saved outputs."},
                ),
                "dpi": ("INT", {
                    "default": 300,
                    "min": 1,
                    "max": 2400,
                    "step": 1,
                    "tooltip": "DPI metadata written when supported by the selected format.",
                }),
                "quality": ("INT", {
                    "default": 100,
                    "min": 1,
                    "max": 100,
                    "step": 1,
                    "tooltip": "Encoder quality for formats that support a quality setting.",
                }),
                "optimize_image": (
                    ["true", "false"],
                    {"tooltip": "Request supported encoders to optimize the saved file."},
                ),
                "lossless_webp": (
                    ["false", "true"],
                    {"tooltip": "Use lossless encoding when extension is webp."},
                ),
                "overwrite_mode": (
                    ["false", "prefix_as_filename"],
                    {"tooltip": "Choose numbered files or overwrite a filename derived from the prefix."},
                ),
                "embed_workflow": (
                    ["true", "false"],
                    {"tooltip": "Embed available workflow metadata in supported output formats."},
                ),
                "show_previews": (
                    ["true", "false"],
                    {"tooltip": "Return contained ComfyUI output previews for saved files."},
                ),
                "metadata_mode": (
                    ["full", "minimal", "none"],
                    {"tooltip": "Select how much available generation metadata to write."},
                ),
                "calculate_aesthetic_score": (
                    ["false", "true"],
                    {"tooltip": "Run the optional aesthetic model and filter images by the threshold."},
                ),
                "allow_aesthetic_remote_code": (
                    ["false", "true"],
                    {"tooltip": "Permit model repository remote code for aesthetic scoring; enable only for a trusted model source."},
                ),
                "aesthetic_precision": (
                    ["auto", "bf16", "fp16", "fp32", "cpu_fp32"],
                    {
                        "default": "auto",
                        "tooltip": "Device and numeric precision policy for the optional aesthetic model.",
                    },
                ),
                "keep_aesthetic_model_loaded": (
                    ["true", "false"],
                    {"tooltip": "Keep the optional aesthetic model in memory between executions."},
                ),
                "aesthetic_threshold": ("FLOAT", {
                    "default": 5.0,
                    "min": 0.0,
                    "max": 10.0,
                    "step": 0.1,
                    "tooltip": "Minimum aesthetic score required for an image to be saved.",
                }),
            },
            "optional": {
                "aesthetic_score": ("STRING", {
                    "forceInput": True,
                    "tooltip": "Optional upstream score text used instead of calculating scores locally.",
                }),
                "on_empty_image": (
                    ["skip", "error"],
                    {
                        "default": "skip",
                        "tooltip": (
                            "What to do when the images input is empty (no image from upstream, for example "
                            "Base64 to Image set to skip). skip: save nothing and print a terminal warning, "
                            "without stopping the workflow. error: stop with an error."
                        ),
                    },
                ),
            },
            "hidden": {
                "prompt": "PROMPT", "extra_pnginfo": "EXTRA_PNGINFO"
            },
        }

    RETURN_TYPES = ("IMAGE", "STRING", "STRING",)
    RETURN_NAMES = ("filtered_images", "files", "scores",)

    FUNCTION = "save_images"

    OUTPUT_NODE = True

    CATEGORY = "ComfyUI Text Processor/IO"
    DESCRIPTION = "Saves images with flexible paths, metadata controls, optional previews, and aesthetic score filtering."
    SEARCH_ALIASES = ["advanced image saver", "save image", "aesthetic saver", "image output", "metadata saver"]
    OUTPUT_TOOLTIPS = (
        "Images that passed optional filtering and remain available for downstream nodes, or no image when the "
        "input was empty and on_empty_image is skip.",
        "Saved file paths.",
        "Aesthetic scores or score diagnostics for input images.",
    )

    def parse_name(self, text):
        if not text:
            return ""
        def replace_time(match):
            fmt = match.group(1)
            try:
                return datetime.now().strftime(fmt)
            except:
                return match.group(0)
        text = re.sub(r'\[time\((.*?)\)\]', replace_time, text)
        return text

    def _is_within_directory(self, path, base_directory):
        try:
            base_directory = os.path.realpath(base_directory)
            path = os.path.realpath(path)
            return os.path.commonpath([path, base_directory]) == base_directory
        except (OSError, ValueError):
            return False

    def resolve_output_folder(self, output_path):
        output_path = self.parse_name(output_path)
        output_dir = os.path.realpath(self.output_dir)

        if output_path in [None, '', "none", "."]:
            return output_dir

        # CRITICAL: workflow-controlled paths must never escape the ComfyUI output directory; there is no
        # opt-in. Keep this check before any file-system call on output_path: on Windows, resolving a
        # UNC name contacts that host.
        if os.path.isabs(output_path):
            print("[AdvancedImageSaver] Absolute output paths are not supported; saving to the ComfyUI output directory.")
            return output_dir

        candidate = os.path.realpath(os.path.join(output_dir, output_path))
        if not self._is_within_directory(candidate, output_dir):
            print("[AdvancedImageSaver] Unsafe output_path blocked; using ComfyUI output directory.")
            return output_dir

        return candidate

    def sanitize_filename_prefix(self, filename_prefix):
        filename_prefix = self.parse_name(filename_prefix)
        filename_prefix = re.sub(r'[\\/]+', "_", filename_prefix)
        filename_prefix = re.sub(r'[<>:"|?*\x00-\x1f]+', "", filename_prefix)
        filename_prefix = filename_prefix.strip().strip(".")
        return filename_prefix or "ComfyUI"

    def sanitize_filename_delimiter(self, filename_delimiter):
        if filename_delimiter is None:
            return "_"
        delimiter = re.sub(r'[\\/]+', "_", str(filename_delimiter))
        delimiter = re.sub(r'[<>:"|?*\x00-\x1f]+', "", delimiter)
        return delimiter

    def build_preview_entry(self, full_output_folder, file_name):
        # IMPORTANT: ComfyUI /view and asset enrichment only serve host-managed output paths.
        output_dir = os.path.realpath(self.output_dir)
        full_output_folder = os.path.realpath(full_output_folder)
        if not self._is_within_directory(full_output_folder, output_dir):
            return None
        if (
            not isinstance(file_name, str)
            or not file_name
            or file_name in {".", ".."}
            or "/" in file_name
            or "\\" in file_name
        ):
            return None
        target_path = os.path.realpath(os.path.join(full_output_folder, file_name))
        if not self._is_within_directory(target_path, output_dir):
            return None

        subfolder = os.path.relpath(full_output_folder, output_dir)
        if subfolder == ".":
            subfolder = ""
        return {
            "filename": file_name,
            "subfolder": subfolder,
            "type": self.type,
        }

    def extract_minimal_metadata(self, prompt):
        """從 prompt 中提取關鍵生成參數"""
        if prompt is None:
            return {}
        
        minimal_data = {
            "positive": "",
            "negative": "",
            "steps": None,
            "cfg": None,
            "sampler": None,
            "scheduler": None,
            "seed": None,
            "model": None,
            "vae": None,
            "size": None
        }
        
        try:
            for node_id, node_data in prompt.items():
                if not isinstance(node_data, dict):
                    continue
                
                class_type = node_data.get("class_type", "")
                inputs = node_data.get("inputs", {})
                
                # 提取正向/負向提示詞
                if class_type in ["CLIPTextEncode", "CLIPTextEncodeSDXL", "CLIPTextEncodeFlux"]:
                    text = inputs.get("text", "")
                    if text:
                        # 嘗試判斷是正向還是負向（通過追蹤連接）
                        if not minimal_data["positive"]:
                            minimal_data["positive"] = text
                        elif not minimal_data["negative"]:
                            minimal_data["negative"] = text
                
                # 提取採樣器參數
                if class_type in ["KSampler", "KSamplerAdvanced", "SamplerCustom", "KSampler (Efficient)"]:
                    if inputs.get("steps"):
                        minimal_data["steps"] = inputs.get("steps")
                    if inputs.get("cfg"):
                        minimal_data["cfg"] = inputs.get("cfg")
                    if inputs.get("sampler_name"):
                        minimal_data["sampler"] = inputs.get("sampler_name")
                    if inputs.get("scheduler"):
                        minimal_data["scheduler"] = inputs.get("scheduler")
                    if inputs.get("seed") is not None:
                        minimal_data["seed"] = inputs.get("seed")
                    if inputs.get("noise_seed") is not None:
                        minimal_data["seed"] = inputs.get("noise_seed")
                
                # 提取模型名稱
                if class_type in ["CheckpointLoaderSimple", "CheckpointLoader", "UNETLoader"]:
                    if inputs.get("ckpt_name"):
                        minimal_data["model"] = inputs.get("ckpt_name")
                    if inputs.get("unet_name"):
                        minimal_data["model"] = inputs.get("unet_name")
                
                # 提取 VAE
                if class_type == "VAELoader":
                    if inputs.get("vae_name"):
                        minimal_data["vae"] = inputs.get("vae_name")
                
                # 提取圖片尺寸
                if class_type in ["EmptyLatentImage", "EmptySD3LatentImage"]:
                    width = inputs.get("width")
                    height = inputs.get("height")
                    if width and height:
                        minimal_data["size"] = f"{width}x{height}"
            
            # 清理空值
            return {k: v for k, v in minimal_data.items() if v is not None and v != ""}
        
        except Exception as e:
            print(f"[AdvancedImageSaver] Error extracting minimal metadata: {e}")
            return {}

    def build_metadata_items(self, prompt, extra_pnginfo, metadata_mode, embed_workflow):
        if metadata_mode == "none":
            return {}

        items_to_save = {}
        minimal_meta = self.extract_minimal_metadata(prompt)

        if metadata_mode == "minimal":
            if minimal_meta:
                items_to_save["parameters"] = json.dumps(minimal_meta)
            return items_to_save

        if embed_workflow:
            if prompt is not None:
                items_to_save["prompt"] = json.dumps(prompt)

            if extra_pnginfo is not None:
                for key, value in extra_pnginfo.items():
                    items_to_save[key] = json.dumps(value)
            return items_to_save

        # CRITICAL: embed_workflow=false must suppress ComfyUI-restorable graph keys in every metadata mode.
        if minimal_meta:
            items_to_save["parameters"] = json.dumps(minimal_meta)

        if extra_pnginfo is not None:
            for key, value in extra_pnginfo.items():
                if key in {"prompt", "workflow"}:
                    continue
                items_to_save[key] = json.dumps(value)

        return items_to_save

    def _get_comfy_model_management(self):
        try:
            return import_module("comfy.model_management")
        except Exception:
            return None

    def _get_aesthetic_device(self):
        mm = self._get_comfy_model_management()
        if mm is not None and hasattr(mm, "get_torch_device"):
            try:
                return mm.get_torch_device()
            except Exception as e:
                print(f"[AdvancedImageSaver] ComfyUI device lookup failed: {e}")

        if torch.cuda.is_available():
            return torch.device("cuda")
        return torch.device("cpu")

    def _should_use_bf16(self, device):
        mm = self._get_comfy_model_management()
        if mm is not None and hasattr(mm, "should_use_bf16"):
            try:
                return bool(mm.should_use_bf16(device))
            except Exception as e:
                print(f"[AdvancedImageSaver] ComfyUI BF16 capability check failed: {e}")

        if getattr(device, "type", None) == "cuda" and hasattr(torch.cuda, "is_bf16_supported"):
            try:
                return bool(torch.cuda.is_bf16_supported())
            except Exception:
                return False
        return False

    def _should_use_fp16(self, device):
        mm = self._get_comfy_model_management()
        if mm is not None and hasattr(mm, "should_use_fp16"):
            try:
                return bool(mm.should_use_fp16(device=device))
            except TypeError:
                try:
                    return bool(mm.should_use_fp16(device))
                except Exception as e:
                    print(f"[AdvancedImageSaver] ComfyUI FP16 capability check failed: {e}")
            except Exception as e:
                print(f"[AdvancedImageSaver] ComfyUI FP16 capability check failed: {e}")

        return getattr(device, "type", None) in {"cuda", "mps", "xpu"}

    def _soft_empty_cache(self):
        mm = self._get_comfy_model_management()
        if mm is not None and hasattr(mm, "soft_empty_cache"):
            try:
                mm.soft_empty_cache()
                return
            except Exception as e:
                print(f"[AdvancedImageSaver] ComfyUI cache cleanup failed: {e}")

        if torch.cuda.is_available():
            try:
                torch.cuda.empty_cache()
            except Exception:
                pass

    def _aesthetic_precision_candidates(self, aesthetic_precision="auto"):
        device = self._get_aesthetic_device()
        device_type = getattr(device, "type", "cpu")

        if aesthetic_precision == "cpu_fp32":
            return [(torch.device("cpu"), torch.float32, "cpu_fp32")]
        if aesthetic_precision == "fp32":
            return [(device, torch.float32, "fp32")]
        if aesthetic_precision == "fp16":
            return [(device, torch.float16, "fp16")]
        if aesthetic_precision == "bf16":
            return [(device, torch.bfloat16, "bf16")]

        candidates = []
        if device_type != "cpu":
            if self._should_use_bf16(device):
                candidates.append((device, torch.bfloat16, "bf16"))
            if self._should_use_fp16(device):
                candidates.append((device, torch.float16, "fp16"))
            candidates.append((device, torch.float32, "fp32"))
        candidates.append((torch.device("cpu"), torch.float32, "cpu_fp32"))

        seen = set()
        unique = []
        for candidate_device, candidate_dtype, label in candidates:
            key = (str(candidate_device), str(candidate_dtype))
            if key in seen:
                continue
            seen.add(key)
            unique.append((candidate_device, candidate_dtype, label))
        return unique

    def clear_aesthetic_predictor(self):
        self.predictor_model = None
        self.predictor_preprocessor = None
        self.aesthetic_status = "unloaded"
        self.aesthetic_device = "unloaded"
        self.aesthetic_dtype = "unloaded"
        self.aesthetic_precision = "auto"
        self._soft_empty_cache()

    def load_predictor(self, allow_remote_code=False, aesthetic_precision="auto"):
        """加載評分模型，如果尚未加載"""
        if self.predictor_model is not None:
            if self.aesthetic_precision == aesthetic_precision or aesthetic_precision == "auto":
                return True
            self.clear_aesthetic_predictor()

        if not allow_remote_code:
            self.aesthetic_status = "failed"
            self.aesthetic_last_error = "Aesthetic scoring requires allow_aesthetic_remote_code=true."
            print("[AdvancedImageSaver] Aesthetic scoring requires allow_aesthetic_remote_code=true.")
            return False
        
        if not AESTHETIC_AVAILABLE or not callable(convert_v2_5_from_siglip):
            self.aesthetic_status = "failed"
            self.aesthetic_last_error = "aesthetic_predictor_v2_5 module not installed."
            print("[AdvancedImageSaver] Aesthetic scoring unavailable: aesthetic_predictor_v2_5 module not installed.")
            print("[AdvancedImageSaver] To install, run: pip install aesthetic-predictor-v2-5")
            return False

        print("[AdvancedImageSaver] Loading Aesthetic Predictor V2.5 model...")
        self.aesthetic_status = "loading"
        self.aesthetic_last_error = ""
        model = None
        preprocessor = None
        try:
            # CRITICAL: this call uses trust_remote_code; keep it behind the explicit UI opt-in.
            model, preprocessor = convert_v2_5_from_siglip(
                low_cpu_mem_usage=True,
                trust_remote_code=True,
            )
        except Exception as e:
            self.clear_aesthetic_predictor()
            self.aesthetic_status = "failed"
            self.aesthetic_last_error = f"model acquisition failed: {e}"
            print(f"[AdvancedImageSaver] Error loading model: {e}")
            return False

        last_error = ""
        for device, dtype, label in self._aesthetic_precision_candidates(aesthetic_precision):
            try:
                if hasattr(model, "to"):
                    model = model.to(device=device, dtype=dtype)
                self.predictor_model = model
                self.predictor_preprocessor = preprocessor
                self.aesthetic_status = "ready"
                self.aesthetic_last_error = ""
                self.aesthetic_device = str(device)
                self.aesthetic_dtype = str(dtype).replace("torch.", "")
                self.aesthetic_precision = aesthetic_precision
                print(f"[AdvancedImageSaver] Model loaded successfully ({label} on {device}).")
                return True
            except Exception as e:
                last_error = f"{label} on {device}: {e}"
                print(f"[AdvancedImageSaver] Aesthetic precision candidate failed: {last_error}")
                self.predictor_model = None
                self.predictor_preprocessor = None
                self._soft_empty_cache()

        self.clear_aesthetic_predictor()
        self.aesthetic_status = "failed"
        self.aesthetic_last_error = f"device/dtype setup failed: {last_error}"
        print(f"[AdvancedImageSaver] Error loading model: {self.aesthetic_last_error}")
        return False

    def _image_tensor_to_pil(self, image_tensor, force_rgb=False):
        if not isinstance(image_tensor, torch.Tensor):
            raise TypeError("image must be a torch.Tensor")

        tensor = image_tensor.detach()
        if tensor.ndim == 4:
            if tensor.shape[0] != 1:
                raise ValueError(f"expected a single image tensor, got batch size {tensor.shape[0]}")
            tensor = tensor[0]
        if tensor.ndim == 2:
            tensor = tensor.unsqueeze(-1)
        if tensor.ndim != 3:
            raise ValueError(f"expected HWC image tensor, got rank {tensor.ndim}")

        channels = tensor.shape[-1]
        if channels not in (1, 3, 4):
            raise ValueError(f"expected 1, 3, or 4 image channels, got {channels}")

        # IMPORTANT: cast before numpy; bfloat16 tensors cannot be converted directly on CPU.
        tensor = tensor.to(device="cpu", dtype=torch.float32)
        tensor = torch.nan_to_num(tensor, nan=0.0, posinf=1.0, neginf=0.0)
        tensor = tensor.clamp(0.0, 1.0)
        array = (tensor.numpy() * 255.0).round().astype(np.uint8)
        array = np.ascontiguousarray(array)

        if channels == 1:
            image = Image.fromarray(array[:, :, 0], mode="L")
        else:
            image = Image.fromarray(array)

        if force_rgb and image.mode != "RGB":
            image = image.convert("RGB")
        return image

    def _aesthetic_tensor_to_pil(self, image_tensor):
        return self._image_tensor_to_pil(image_tensor, force_rgb=True)

    def _parse_aesthetic_scores(self, aesthetic_score):
        if aesthetic_score is None:
            return []

        if isinstance(aesthetic_score, (int, float)):
            return [float(aesthetic_score)]

        raw_items = aesthetic_score if isinstance(aesthetic_score, (list, tuple)) else [aesthetic_score]
        scores = []
        for item in raw_items:
            if isinstance(item, (int, float)):
                scores.append(float(item))
                continue
            if item is None:
                continue
            text = str(item).strip()
            if not text:
                continue
            text = text.strip("[]()")
            for token in re.split(r"[\s,;]+", text):
                if not token:
                    continue
                try:
                    scores.append(float(token))
                except ValueError:
                    print(f"[AdvancedImageSaver] Ignoring invalid aesthetic score token: {token}")
        return scores

    def _aesthetic_score_for_index(self, parsed_scores, idx):
        if not parsed_scores:
            return None
        if idx < len(parsed_scores):
            return parsed_scores[idx]
        return parsed_scores[-1]

    def _coerce_score_result(self, score_result):
        if isinstance(score_result, AestheticScoreResult):
            return score_result
        if score_result is None:
            return AestheticScoreResult(value=None)
        try:
            return AestheticScoreResult(value=float(score_result))
        except (TypeError, ValueError):
            return AestheticScoreResult(value=None, error=str(score_result))

    def get_aesthetic_score(self, image_tensor):
        """計算單張圖片的美學分數"""
        try:
            image = self._aesthetic_tensor_to_pil(image_tensor)
            
            # Preprocess
            pixel_values = self.predictor_preprocessor(images=image, return_tensors="pt").pixel_values

            if isinstance(pixel_values, torch.Tensor):
                target_device = None if self.aesthetic_device == "unloaded" else self.aesthetic_device
                dtype_map = {
                    "bfloat16": torch.bfloat16,
                    "float16": torch.float16,
                    "float32": torch.float32,
                }
                target_dtype = dtype_map.get(self.aesthetic_dtype)
                to_kwargs = {}
                if target_device is not None:
                    to_kwargs["device"] = target_device
                if target_dtype is not None:
                    to_kwargs["dtype"] = target_dtype
                if to_kwargs:
                    pixel_values = pixel_values.to(**to_kwargs)

            # Predict
            with torch.inference_mode():
                model_output = self.predictor_model(pixel_values)
                logits = getattr(model_output, "logits", model_output)
                if isinstance(logits, torch.Tensor):
                    logits = logits.squeeze().float().detach().cpu()
                    score = logits.reshape(-1)[0].item()
                else:
                    score = np.asarray(logits).squeeze().reshape(-1)[0]
            
            return AestheticScoreResult(value=float(score))
        except Exception as e:
            print(f"[AdvancedImageSaver] Prediction failed: {e}")
            return AestheticScoreResult(value=None, error=str(e))

    def save_images(self, images, output_path='', allow_absolute_output_path="false",
                    filename_prefix="ComfyUI", filename_delimiter='_',
                    extension='png', dpi=300, quality=100, optimize_image="true", lossless_webp="false", 
                    prompt=None, extra_pnginfo=None, overwrite_mode='false', filename_number_padding=4, 
                    filename_number_start='false', embed_workflow="true", show_previews="true", 
                    metadata_mode="full", calculate_aesthetic_score="false",
                    allow_aesthetic_remote_code="false", aesthetic_precision="auto",
                    keep_aesthetic_model_loaded="true", aesthetic_threshold=5.0,
                    aesthetic_score=None, on_empty_image="skip"):

        # Guard: this must stay the first statement and must test `images is None` only. Core passes an
        # upstream None straight into this input. Below this line the node may load the aesthetic model
        # and create the output directory, which an empty input must never cause. Widening the test to
        # malformed tensors would hide upstream bugs, and returning an ExecutionBlocker or a placeholder
        # image would block or condition consumers that already skip None. The keyword default must equal
        # the widget default, because prompts saved before this input existed do not carry it.
        if images is None and isinstance(on_empty_image, str) and on_empty_image == "skip":
            logger.warning(EMPTY_IMAGE_WARNING)
            return {
                "ui": {"images": [], "files": [], "scores": [], "filtered_scores": []},
                "result": (None, [], []),
            }

        delimiter = self.sanitize_filename_delimiter(filename_delimiter)
        number_padding = filename_number_padding
        lossless_webp = (lossless_webp == "true")
        optimize_image = (optimize_image == "true")
        embed_workflow_bool = (embed_workflow == "true")
        calculate_score_bool = (calculate_aesthetic_score == "true")
        allow_aesthetic_remote_code_bool = (allow_aesthetic_remote_code == "true")
        # metadata_mode: "full" | "minimal" | "none"

        if calculate_score_bool:
            if not allow_aesthetic_remote_code_bool:
                calculate_score_bool = False
                print("[AdvancedImageSaver] Aesthetic scoring disabled; allow_aesthetic_remote_code must be true.")
            elif not self.load_predictor(
                allow_remote_code=True,
                aesthetic_precision=aesthetic_precision,
            ):
                calculate_score_bool = False
                print("[AdvancedImageSaver] Aesthetic scoring disabled for this run.")

        filename_prefix = self.sanitize_filename_prefix(filename_prefix)
        # allow_absolute_output_path is retired: Core still passes it by name, and it is never read.
        full_output_folder = self.resolve_output_folder(output_path)
        
        if not os.path.exists(full_output_folder):
            try:
                os.makedirs(full_output_folder, exist_ok=True)
            except Exception as e:
                print(f"[AdvancedImageSaver] Error creating directory: {e}")
                full_output_folder = self.output_dir

        if filename_number_start == 'true':
            pattern = f"(\\d+){re.escape(delimiter)}{re.escape(filename_prefix)}"
        else:
            pattern = f"{re.escape(filename_prefix)}{re.escape(delimiter)}(\\d+)"

        existing_counters = []
        if os.path.exists(full_output_folder):
            for filename in os.listdir(full_output_folder):
                match = re.search(pattern, filename)
                if match:
                    try:
                        existing_counters.append(int(match.group(1)))
                    except ValueError:
                        pass
        
        existing_counters.sort(reverse=True)
        counter = existing_counters[0] + 1 if existing_counters else 1

        valid_extensions = ['png', 'jpg', 'jpeg', 'webp', 'bmp', 'tiff']
        if extension not in valid_extensions:
            print(f"[AdvancedImageSaver] Invalid extension: {extension}, defaulting to png")
            extension = 'png'
        file_extension = '.' + extension

        results = list()
        output_files = list()
        score_outputs = list()
        filtered_scores = list()
        valid_images_list = list() 
        parsed_aesthetic_scores = self._parse_aesthetic_scores(aesthetic_score)

        for idx, image in enumerate(images):
            
            should_save = True
            current_score_val = None
            current_score_error = ""

            if calculate_score_bool and self.predictor_model is not None:
                score_result = self._coerce_score_result(self.get_aesthetic_score(image))
                current_score_val = score_result.value
                current_score_error = score_result.error
                if current_score_val is not None:
                    print(f"[AdvancedImageSaver] Image {idx} Score: {current_score_val:.4f}")
                elif current_score_error:
                    print(f"[AdvancedImageSaver] Image {idx} Score unavailable: {current_score_error}")

            elif parsed_aesthetic_scores:
                current_score_val = self._aesthetic_score_for_index(parsed_aesthetic_scores, idx)
            
            if current_score_val is not None:
                score_label = f"{current_score_val:.4f}"
            elif current_score_error:
                score_label = f"ERROR: {current_score_error}"
            else:
                score_label = "N/A"
            score_outputs.append(score_label)

            if current_score_val is not None:
                if current_score_val < aesthetic_threshold:
                    filtered_scores.append(score_label)
                    continue 
            
            valid_images_list.append(image)

            img = self._image_tensor_to_pil(image)

            exif_data = None
            if metadata_mode != "none":
                items_to_save = self.build_metadata_items(
                    prompt=prompt,
                    extra_pnginfo=extra_pnginfo,
                    metadata_mode=metadata_mode,
                    embed_workflow=embed_workflow_bool,
                )

                if extension == 'webp':
                    img_exif = img.getexif()
                    if "parameters" in items_to_save:
                        img_exif[0x010f] = "Parameters:" + items_to_save["parameters"]
                    elif "prompt" in items_to_save:
                        img_exif[0x010f] = "Prompt:" + items_to_save["prompt"]
                    
                    secondary_metadata = {
                        key: value
                        for key, value in items_to_save.items()
                        if key not in ["prompt", "parameters"]
                    }

                    if "workflow" in secondary_metadata:
                        img_exif[0x010e] = "Workflow:" + secondary_metadata["workflow"]
                    elif secondary_metadata:
                        img_exif[0x010e] = "Metadata:" + json.dumps(secondary_metadata)
                        
                    exif_data = img_exif.tobytes()
                else:
                    # PNG
                    metadata = PngInfo()
                    for key, value in items_to_save.items():
                        metadata.add_text(key, value)
                    exif_data = metadata

            if overwrite_mode == 'prefix_as_filename':
                file_name = f"{filename_prefix}{file_extension}"
            else:
                if filename_number_start == 'true':
                    file_name = f"{counter:0{number_padding}}{delimiter}{filename_prefix}{file_extension}"
                else:
                    file_name = f"{filename_prefix}{delimiter}{counter:0{number_padding}}{file_extension}"
                
                while os.path.exists(os.path.join(full_output_folder, file_name)):
                    counter += 1
                    if filename_number_start == 'true':
                        file_name = f"{counter:0{number_padding}}{delimiter}{filename_prefix}{file_extension}"
                    else:
                        file_name = f"{filename_prefix}{delimiter}{counter:0{number_padding}}{file_extension}"

            try:
                full_file_path = os.path.realpath(os.path.join(full_output_folder, file_name))
                if not self._is_within_directory(full_file_path, full_output_folder):
                    raise ValueError(f"Unsafe output file path blocked: {file_name!r}")
                
                if extension in ["jpg", "jpeg"]:
                    if img.mode != "RGB":
                        img = img.convert("RGB")
                    img.save(full_file_path, quality=quality, optimize=optimize_image, dpi=(dpi, dpi))
                elif extension == 'webp':
                    save_kwargs = {"quality": quality, "lossless": lossless_webp}
                    if exif_data is not None:
                        save_kwargs["exif"] = exif_data
                    img.save(full_file_path, **save_kwargs)
                elif extension == 'png':
                    save_kwargs = {"optimize": optimize_image, "dpi": (dpi, dpi)}
                    if exif_data is not None:
                        save_kwargs["pnginfo"] = exif_data
                    img.save(full_file_path, **save_kwargs)
                elif extension == 'bmp':
                    if img.mode != "RGB":
                        img = img.convert("RGB")
                    img.save(full_file_path)
                elif extension == 'tiff':
                    # TIFF does not reliably support Pillow's optimize/quality params across versions.
                    img.save(full_file_path, compression="tiff_deflate")
                else:
                    img.save(full_file_path)

                print(f"[AdvancedImageSaver] Saved: {full_file_path}")
                output_files.append(full_file_path)

                if show_previews == 'true':
                    preview_entry = self.build_preview_entry(full_output_folder, file_name)
                    if preview_entry is not None:
                        results.append(preview_entry)
                    else:
                        print("[AdvancedImageSaver] Preview omitted; output path is outside ComfyUI output directory.")

            except OSError as e:
                print(f"[AdvancedImageSaver] OSError: Unable to save file to {full_file_path}: {e}")
            except Exception as e:
                print(f"[AdvancedImageSaver] Error: {e}")

            if overwrite_mode == 'false':
                counter += 1
        
        if len(valid_images_list) > 0:
            filtered_images_out = torch.stack(valid_images_list)
        else:

            filtered_images_out = torch.empty((0, 1, 1, 3))

        if keep_aesthetic_model_loaded == "false":
            self.clear_aesthetic_predictor()

        ui_payload = {
            "images": results if show_previews == 'true' else [],
            "files": output_files,
            "scores": score_outputs,
            "filtered_scores": filtered_scores,
        }

        if show_previews == 'true':
            return {"ui": ui_payload, "result": (filtered_images_out, output_files, score_outputs)}
        else:
            return {"ui": ui_payload, "result": (filtered_images_out, output_files, score_outputs)}
