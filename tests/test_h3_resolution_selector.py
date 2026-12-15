import ast
import functools
import importlib
import json
import math
import re
import unittest
from fractions import Fraction
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
CONTRACT_PATH = ROOT / "tests" / "fixtures" / "h3_resolution_selector_contract_v1.json"
MODULE_PATH = ROOT / "h3_resolution_selector.py"
FORBIDDEN_PUBLIC_TEXT = re.compile(
    r"(?i)(?:[A-Z]:\\|/home/|\.planning|reference/|https?://|api[_-]?key|cookie|secret)"
)
MODES = ("scale by multiplier", "target dimensions", "megapixels", "single pass")
CANVASES = ("native", "token_cap")
POLICIES = ("any", "3d_trained")
TRAINED = (Fraction(2), Fraction(9, 4), Fraction(5, 2), Fraction(4))
FACTOR_MIN = Fraction(11, 10)
FACTOR_MAX = Fraction(4)
MAX_TOKENS = 1008
# Inputs each mode reads besides aspect_ratio and final_canvas; everything else must be ignored.
READ_BY_MODE = {
    "scale by multiplier": ("scale_by", "factor_policy"),
    "target dimensions": ("target_width", "target_height", "factor_policy"),
    "megapixels": ("stage1_megapixels", "factor_policy"),
    "single pass": (),
}
MODE_INPUTS = ("scale_by", "target_width", "target_height", "stage1_megapixels", "factor_policy")
INPUT_ORDER = (
    "aspect_ratio",
    "final_canvas",
    "stage1_mode",
    "scale_by",
    "target_width",
    "target_height",
    "stage1_megapixels",
    "factor_policy",
)


@functools.lru_cache(maxsize=None)
def _contract():
    return json.loads(CONTRACT_PATH.read_text(encoding="utf-8"))


def _module():
    return importlib.import_module("h3_resolution_selector")


@functools.lru_cache(maxsize=None)
def _defaults():
    return {item["name"]: item["default"] for item in _contract()["node"]["inputs"]}


def _labels():
    return [entry["aspect_ratio"] for entry in _contract()["canvases"]["native"]]


@functools.lru_cache(maxsize=None)
def _canvas_table():
    table = {}
    for canvas, entries in _contract()["canvases"].items():
        for entry in entries:
            table[(entry["aspect_ratio"], canvas)] = (entry["width"], entry["height"])
    return table


def _run(node, **overrides):
    inputs = dict(_defaults())
    inputs.update(overrides)
    return node.select_h3_resolution(**inputs)


def _node():
    return _module().H3ResolutionSelector()


@functools.lru_cache(maxsize=None)
def _menu(width, height):
    """Brute-force every equal-factor stage-1 grid size; independent of the node's construction."""
    grid_w, grid_h = width // 32, height // 32
    menu = []
    for stage_w in range(1, grid_w + 1):
        if (stage_w * grid_h) % grid_w:
            continue
        stage_h = stage_w * grid_h // grid_w
        factor = Fraction(grid_w, stage_w)
        if FACTOR_MIN <= factor <= FACTOR_MAX:
            menu.append((factor, stage_w * 32, stage_h * 32))
    return menu


def _expected(label, canvas, policy, mode, args):
    """Oracle: final size, stage-1 size, factor and fallback flag from the planning rules."""
    width, height = _canvas_table()[(label, canvas)]
    if mode == "single pass":
        return width, height, width, height, Fraction(1), False
    menu = _menu(width, height)
    fallback = False
    if policy == "3d_trained":
        trained = [item for item in menu if item[0] in TRAINED]
        if trained:
            menu = trained
        else:
            fallback = True
    if mode == "scale by multiplier":
        target = Fraction(round(args["scale_by"] * 100), 100)
        key = lambda item: (abs(item[0] - target), item[0])
    elif mode == "target dimensions":
        key = lambda item: (
            max(
                abs(Fraction(item[1], args["target_width"]) - 1),
                abs(Fraction(item[2], args["target_height"]) - 1),
            ),
            item[0],
        )
    else:
        pixels = Fraction(round(args["stage1_megapixels"] * 100), 100) * 1024 * 1024
        key = lambda item: (abs(item[1] * item[2] - pixels), item[0])
    factor, stage_w, stage_h = min(menu, key=key)
    return width, height, stage_w, stage_h, factor, fallback


def _grid():
    """The 36,128-case design grid: 8 presets x 2 canvases x 2 policies x 1,129 mode arguments."""
    for label in _labels():
        for canvas in CANVASES:
            for policy in POLICIES:
                for step in range(110, 401):
                    yield label, canvas, policy, "scale by multiplier", {"scale_by": step / 100}
                for step in range(5, 401):
                    yield label, canvas, policy, "megapixels", {"stage1_megapixels": step / 100}
                for target_w in range(64, 2049, 96):
                    for target_h in range(64, 2049, 96):
                        yield (
                            label,
                            canvas,
                            policy,
                            "target dimensions",
                            {"target_width": target_w, "target_height": target_h},
                        )
                yield label, canvas, policy, "single pass", {}


def _selflift_low(final_w, final_h, scale):
    """Low-resolution latent size rule of the SelfLift sampler, in pixels (latent grid 16)."""
    latent_h, latent_w = final_h // 16, final_w // 16
    low_h = max(2, round(latent_h * scale / 2) * 2)
    low_w = max(2, round(latent_w * scale / 2) * 2)
    return low_w * 16, low_h * 16


def _lbh_scale_by(stage_w, stage_h, factor, align=32):
    """Scale-by target rule of the LBH 2D latent upscaler, in pixels."""
    latent_w, latent_h = stage_w // 16, stage_h // 16
    return (
        round(latent_w * 16 * factor / align) * align,
        round(latent_h * 16 * factor / align) * align,
    )


class H3ResolutionSelectorContractTests(unittest.TestCase):
    def test_identity_schema_and_tooltips_match_contract(self):
        module = _module()
        text = CONTRACT_PATH.read_text(encoding="utf-8")
        self.assertIsNone(FORBIDDEN_PUBLIC_TEXT.search(text))
        expected = json.loads(text)["node"]
        node_class = module.H3ResolutionSelector

        self.assertEqual({expected["id"]: node_class}, module.NODE_CLASS_MAPPINGS)
        self.assertEqual(
            {expected["id"]: expected["display_name"]}, module.NODE_DISPLAY_NAME_MAPPINGS
        )
        self.assertEqual(expected["class"], node_class.__name__)
        self.assertEqual(expected["category"], node_class.CATEGORY)
        self.assertEqual(expected["function"], node_class.FUNCTION)
        self.assertEqual(expected["description"], node_class.DESCRIPTION)
        self.assertEqual(tuple(expected["search_aliases"]), tuple(node_class.SEARCH_ALIASES))
        self.assertFalse(getattr(node_class, "OUTPUT_NODE", False))
        self.assertFalse(hasattr(node_class, "IS_CHANGED"))
        self.assertFalse(hasattr(node_class, "VALIDATE_INPUTS"))
        self.assertTrue(callable(getattr(node_class, expected["function"])))

        input_types = node_class.INPUT_TYPES()
        self.assertEqual(["required"], list(input_types))
        required = input_types["required"]
        self.assertEqual(list(INPUT_ORDER), list(required))
        self.assertEqual(list(INPUT_ORDER), [item["name"] for item in expected["inputs"]])
        for item in expected["inputs"]:
            with self.subTest(input=item["name"]):
                kind, options = required[item["name"]]
                if item["type"] == "COMBO":
                    self.assertEqual(list(item["options"]), list(kind))
                    wanted = {"default": item["default"], "tooltip": item["tooltip"]}
                else:
                    self.assertEqual(item["type"], kind)
                    wanted = {
                        "default": item["default"],
                        "min": item["min"],
                        "max": item["max"],
                        "step": item["step"],
                        "tooltip": item["tooltip"],
                    }
                if item.get("advanced"):
                    wanted["advanced"] = True
                self.assertEqual(wanted, options)
                self.assertEqual(type(item["default"]), type(options["default"]))

        self.assertEqual(
            tuple(item["type"] for item in expected["outputs"]), tuple(node_class.RETURN_TYPES)
        )
        self.assertEqual(
            tuple(item["name"] for item in expected["outputs"]), tuple(node_class.RETURN_NAMES)
        )
        self.assertEqual(
            tuple(item["tooltip"] for item in expected["outputs"]),
            tuple(node_class.OUTPUT_TOOLTIPS),
        )

    def test_native_canvases_match_pinned_core_table(self):
        node = _node()
        entries = _contract()["canvases"]["native"]
        self.assertEqual(8, len(entries))
        for entry in entries:
            with self.subTest(aspect_ratio=entry["aspect_ratio"]):
                result = _run(
                    node,
                    aspect_ratio=entry["aspect_ratio"],
                    final_canvas="native",
                    stage1_mode="single pass",
                )
                self.assertEqual((entry["width"], entry["height"]), result[:2])
                self.assertEqual(entry["tokens_per_frame"], result[6])

    def test_token_cap_canvases_are_largest_same_aspect_within_1008(self):
        node = _node()
        entries = _contract()["canvases"]["token_cap"]
        self.assertEqual(8, len(entries))
        for entry in entries:
            with self.subTest(aspect_ratio=entry["aspect_ratio"]):
                result = _run(
                    node,
                    aspect_ratio=entry["aspect_ratio"],
                    final_canvas="token_cap",
                    stage1_mode="single pass",
                )
                width, height = result[:2]
                self.assertEqual((entry["width"], entry["height"]), (width, height))
                grid_w, grid_h = width // 32, height // 32
                self.assertLessEqual(grid_w * grid_h, MAX_TOKENS)
                unit_w, unit_h = grid_w // math.gcd(grid_w, grid_h), grid_h // math.gcd(grid_w, grid_h)
                step = math.gcd(grid_w, grid_h) + 1
                self.assertGreater(step * step * unit_w * unit_h, MAX_TOKENS)
                native = _canvas_table()[(entry["aspect_ratio"], "native")]
                self.assertGreaterEqual(width * height, native[0] * native[1])

    def test_every_canvas_has_a_two_stage_candidate(self):
        node = _node()
        for (label, canvas), (width, height) in _canvas_table().items():
            with self.subTest(aspect_ratio=label, final_canvas=canvas):
                self.assertTrue(_menu(width, height))
                result = _run(
                    node,
                    aspect_ratio=label,
                    final_canvas=canvas,
                    stage1_mode="scale by multiplier",
                    scale_by=1.5,
                )
                factor = Fraction(width, result[2])
                self.assertTrue(FACTOR_MIN <= factor <= FACTOR_MAX)
                self.assertNotEqual((width, height), tuple(result[2:4]))

    def test_selection_table_matches_contract(self):
        node = _node()
        rows = _contract()["selection_rows"]
        self.assertEqual(768, len(rows))
        modes_seen = set()
        for row in rows:
            overrides = {
                key: row[key]
                for key in (
                    "aspect_ratio",
                    "final_canvas",
                    "stage1_mode",
                    "factor_policy",
                    *MODE_INPUTS,
                )
                if key in row
            }
            result = _run(node, **overrides)
            actual = {
                "width": result[0],
                "height": result[1],
                "stage1_width": result[2],
                "stage1_height": result[3],
                "upscale_factor": result[4],
                "stage1_scale": result[5],
                "tokens_per_frame": result[6],
                "info": result[7],
            }
            wanted = {key: row[key] for key in actual}
            self.assertEqual(wanted, actual, msg=json.dumps(overrides))
            self.assertEqual(Fraction(row["factor"]), Fraction(result[0], result[2]))
            self.assertEqual(row["fallback"], "unavailable, nearest factor used" in result[7])
            self.assertEqual(
                (int, int, int, int, float, float, int, str), tuple(type(v) for v in result)
            )
            modes_seen.add(row["stage1_mode"])
        self.assertEqual(set(MODES), modes_seen)

    def test_invariants_over_every_mode(self):
        node = _node()
        counts = dict.fromkeys(MODES, 0)
        for label, canvas, policy, mode, args in _grid():
            result = _run(
                node,
                aspect_ratio=label,
                final_canvas=canvas,
                stage1_mode=mode,
                factor_policy=policy,
                **args,
            )
            width, height, stage_w, stage_h = result[:4]
            wanted = _expected(label, canvas, policy, mode, args)
            context = (label, canvas, policy, mode, args)
            self.assertEqual(wanted[:4], (width, height, stage_w, stage_h), msg=context)
            self.assertEqual(
                (0, 0, 0, 0), (width % 32, height % 32, stage_w % 32, stage_h % 32), msg=context
            )
            self.assertLessEqual((width // 32) * (height // 32), MAX_TOKENS, msg=context)
            self.assertEqual(stage_w * height, stage_h * width, msg=context)
            factor = Fraction(width, stage_w)
            self.assertEqual(wanted[4], factor, msg=context)
            if mode == "single pass":
                self.assertEqual(1, factor, msg=context)
            else:
                self.assertTrue(FACTOR_MIN <= factor <= FACTOR_MAX, msg=context)
            counts[mode] += 1
        self.assertEqual(
            {"scale by multiplier": 9312, "target dimensions": 14112, "megapixels": 12672, "single pass": 32},
            counts,
        )
        self.assertEqual(36128, sum(counts.values()))

    def test_unread_inputs_never_change_the_result(self):
        node = _node()
        variations = {
            "scale_by": (1.1, 2.7, 4.0),
            "target_width": (64, 1000, 8192),
            "target_height": (64, 1000, 8192),
            "stage1_megapixels": (0.05, 2.0, 4.0),
            "factor_policy": POLICIES,
        }
        probes = (
            ("16:9 (Widescreen)", "native"),
            ("3:4 (Portrait Standard)", "token_cap"),
            ("21:9 (Ultrawide)", "native"),
            ("1:1 (Square)", "token_cap"),
        )
        for mode in MODES:
            unread = [name for name in MODE_INPUTS if name not in READ_BY_MODE[mode]]
            for label, canvas in probes:
                base = {
                    "aspect_ratio": label,
                    "final_canvas": canvas,
                    "stage1_mode": mode,
                    "scale_by": 1.8,
                    "target_width": 672,
                    "target_height": 928,
                    "stage1_megapixels": 0.4,
                    "factor_policy": "any",
                }
                baseline = _run(node, **base)
                for name in unread:
                    for value in variations[name]:
                        with self.subTest(mode=mode, aspect_ratio=label, changed=name, value=value):
                            self.assertEqual(baseline, _run(node, **{**base, name: value}))
                with self.subTest(mode=mode, aspect_ratio=label, changed="all unread"):
                    everything = {name: variations[name][-1] for name in unread}
                    self.assertEqual(baseline, _run(node, **{**base, **everything}))

    def test_defaults_agree_for_the_default_preset(self):
        node = _node()
        defaults = _defaults()
        self.assertEqual("16:9 (Widescreen)", defaults["aspect_ratio"])
        self.assertEqual("native", defaults["final_canvas"])
        for mode in MODES[:3]:
            with self.subTest(mode=mode):
                result = _run(node, stage1_mode=mode)
                self.assertEqual((1344, 768), result[:2])
                self.assertEqual((896, 512), result[2:4])

    def test_ties_and_quantization(self):
        node = _node()
        portrait = "3:4 (Portrait Standard)"
        tie = _run(node, aspect_ratio=portrait, stage1_mode="scale by multiplier", scale_by=1.8)
        self.assertEqual((768, 1024, 480, 640), tie[:4])
        self.assertEqual(Fraction(8, 5), Fraction(768, 480))
        for nearby in (1.799999, 1.800001, 1.8049, 1.7951):
            with self.subTest(scale_by=nearby):
                self.assertEqual(
                    tie,
                    _run(node, aspect_ratio=portrait, stage1_mode="scale by multiplier", scale_by=nearby),
                )
        square = _run(
            node,
            aspect_ratio="1:1 (Square)",
            stage1_mode="target dimensions",
            target_width=208,
            target_height=208,
        )
        self.assertEqual((768, 768, 224, 224), square[:4])
        # Quantized megapixels: values inside one 0.01 step choose the same candidate.
        first = _run(node, stage1_mode="megapixels", stage1_megapixels=0.45)
        self.assertEqual(first, _run(node, stage1_mode="megapixels", stage1_megapixels=0.4504))
        self.assertEqual(first, _run(node, stage1_mode="megapixels", stage1_megapixels=0.4496))
        # Inputs at the edge of a 0.01 cell that holds the midpoint between two candidate areas: the
        # quantized value (0.06, 0.07, 0.15) picks a 256, 256 and 384 pixel stage 1, while the raw
        # value would pick the neighbouring candidate (224, 288 and 416 pixels).
        for megapixels, stage1 in ((0.05501, 256), (0.07499, 256), (0.15499, 384)):
            with self.subTest(stage1_megapixels=megapixels):
                result = _run(
                    node,
                    aspect_ratio="1:1 (Square)",
                    stage1_mode="megapixels",
                    stage1_megapixels=megapixels,
                )
                self.assertEqual((stage1, stage1), result[2:4])
                self.assertEqual(
                    (stage1, stage1),
                    _expected("1:1 (Square)", "native", "any", "megapixels", {"stage1_megapixels": megapixels})[2:4],
                )

    def test_3d_trained_policy_and_fallback(self):
        node = _node()
        fallback_canvases = set()
        for (label, canvas), (width, height) in _canvas_table().items():
            menu = _menu(width, height)
            has_trained = any(item[0] in TRAINED for item in menu)
            if not has_trained:
                fallback_canvases.add((label, canvas))
            for mode, args in (
                ("scale by multiplier", {"scale_by": 1.5}),
                ("target dimensions", {"target_width": 896, "target_height": 512}),
                ("megapixels", {"stage1_megapixels": 0.45}),
            ):
                with self.subTest(aspect_ratio=label, final_canvas=canvas, mode=mode):
                    trained = _run(
                        node,
                        aspect_ratio=label,
                        final_canvas=canvas,
                        stage1_mode=mode,
                        factor_policy="3d_trained",
                        **args,
                    )
                    anyone = _run(
                        node,
                        aspect_ratio=label,
                        final_canvas=canvas,
                        stage1_mode=mode,
                        factor_policy="any",
                        **args,
                    )
                    if has_trained:
                        self.assertIn(Fraction(width, trained[2]), TRAINED)
                        self.assertNotIn("unavailable", trained[7])
                    else:
                        self.assertEqual(anyone[:7], trained[:7])
                        self.assertTrue(
                            trained[7].endswith(
                                f"{mode}, policy 3d_trained unavailable, nearest factor used"
                            )
                        )
                        self.assertNotIn("unavailable", anyone[7])
        self.assertIn(("21:9 (Ultrawide)", "native"), fallback_canvases)
        self.assertIn(("21:9 (Ultrawide)", "token_cap"), fallback_canvases)
        self.assertIn(("1:1 (Square)", "token_cap"), fallback_canvases)
        single = _run(
            node,
            aspect_ratio="21:9 (Ultrawide)",
            stage1_mode="single pass",
            factor_policy="3d_trained",
        )
        self.assertNotIn("unavailable", single[7])

    def test_consumer_reproduction(self):
        node = _node()
        for label, canvas, policy, mode, args in _grid():
            result = _run(
                node,
                aspect_ratio=label,
                final_canvas=canvas,
                stage1_mode=mode,
                factor_policy=policy,
                **args,
            )
            width, height, stage_w, stage_h, factor, scale = result[:6]
            context = (label, canvas, policy, mode, args)
            self.assertEqual((stage_w, stage_h), _selflift_low(width, height, scale), msg=context)
            self.assertEqual((width, height), _lbh_scale_by(stage_w, stage_h, factor), msg=context)
            # Core MiniMaxH3LatentUpscaleWithModel targets height // 16 and width // 16 exactly.
            self.assertEqual((0, 0), (width % 16, height % 16), msg=context)
            ratio = Fraction(width, stage_w)
            self.assertEqual(width // 16, (stage_w // 16) * ratio, msg=context)
            self.assertEqual(height // 16, (stage_h // 16) * ratio, msg=context)

    def test_invalid_direct_inputs_raise_frozen_errors(self):
        node = _node()
        messages = _contract()["error_messages"]
        self.assertEqual(set(INPUT_ORDER), set(messages))
        bad_float = (None, True, False, "2", [2.0], float("nan"), float("inf"), float("-inf"))
        bad_int = (None, True, False, "896", 896.0, [896], float("nan"), 63, 8193, -1, 0)
        invalid = {
            "aspect_ratio": ("16:9", "16:9 (widescreen)", "", None, 7, ["16:9 (Widescreen)"]),
            "final_canvas": ("Native", "token cap", "", None, 1, True),
            "stage1_mode": ("scale_by", "single_pass", "", None, 0, ["megapixels"]),
            "scale_by": (*bad_float, 1.0999, 4.0001, 0.0, -2.0, 1, 5),
            "target_width": bad_int,
            "target_height": bad_int,
            "stage1_megapixels": (*bad_float, 0.0499, 4.0001, 0.0, -1.0, 5),
            "factor_policy": ("3d", "ANY", "", None, 0, ["any"]),
        }
        for mode in MODES:
            for name, values in invalid.items():
                if name == "stage1_mode":
                    continue
                for value in values:
                    with self.subTest(mode=mode, input=name, value=repr(value)):
                        with self.assertRaisesRegex(
                            ValueError, "^" + re.escape(messages[name]) + "$"
                        ):
                            _run(node, stage1_mode=mode, **{name: value})
        # `stage1_mode` itself is the one input that cannot be varied per mode.
        for value in invalid["stage1_mode"]:
            with self.subTest(input="stage1_mode", value=repr(value)):
                with self.assertRaisesRegex(
                    ValueError, "^" + re.escape(messages["stage1_mode"]) + "$"
                ):
                    _run(node, stage1_mode=value)
        # Boundary values are accepted, including whole numbers for the float inputs.
        for kwargs in (
            {"scale_by": 1.1},
            {"scale_by": 4.0},
            {"scale_by": 2},
            {"stage1_megapixels": 0.05},
            {"stage1_megapixels": 4.0},
            {"stage1_megapixels": 1},
            {"target_width": 64, "target_height": 8192},
            {"target_width": 8192, "target_height": 64},
        ):
            with self.subTest(accepted=kwargs):
                self.assertEqual(8, len(_run(node, **kwargs)))
        # Several invalid inputs: the first one in input order is reported.
        ordered = (
            ("aspect_ratio", "final_canvas"),
            ("final_canvas", "stage1_mode"),
            ("stage1_mode", "scale_by"),
            ("scale_by", "target_width"),
            ("target_width", "stage1_megapixels"),
            ("target_height", "stage1_megapixels"),
            ("stage1_megapixels", "factor_policy"),
            ("aspect_ratio", "factor_policy"),
        )
        for first, second in ordered:
            with self.subTest(first=first, second=second):
                with self.assertRaisesRegex(
                    ValueError, "^" + re.escape(messages[first]) + "$"
                ):
                    _run(node, **{first: invalid[first][0], second: invalid[second][0]})
        with self.assertRaisesRegex(ValueError, "^" + re.escape(messages["target_width"]) + "$"):
            _run(node, target_height=63, target_width=63)

    def test_module_uses_standard_library_only(self):
        _module()
        source = MODULE_PATH.read_text(encoding="utf-8")
        tree = ast.parse(source)
        imported = set()
        for item in ast.walk(tree):
            if isinstance(item, ast.Import):
                imported.update(alias.name.split(".")[0] for alias in item.names)
            elif isinstance(item, ast.ImportFrom):
                self.assertEqual(0, item.level)
                imported.add((item.module or "").split(".")[0])
            elif isinstance(item, ast.Call) and isinstance(item.func, ast.Name):
                self.assertNotIn(item.func.id, {"compile", "exec", "eval", "__import__", "open"})
        self.assertLessEqual(imported, {"__future__", "fractions", "math"})
        for forbidden in ("torch", "comfy", "numpy", "urllib", "socket", "requests", "subprocess"):
            self.assertNotIn(forbidden, imported)
        self.assertIsNone(re.search(r"\b(?:compile|exec|eval)\(", source))


if __name__ == "__main__":
    unittest.main()
