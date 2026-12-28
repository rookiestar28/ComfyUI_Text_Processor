import os
import random
import re
import folder_paths


PLUGIN_WILDCARD_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'wildcards')


def get_comfyui_base_path():
    return getattr(folder_paths, "base_path", os.getcwd())


def get_wildcard_dir():
    """Get or create the wildcards directory safely."""
    wildcard_path = os.path.join(get_comfyui_base_path(), 'wildcards')
    if not os.path.exists(wildcard_path):
        try:
            os.makedirs(wildcard_path, exist_ok=True)
        except Exception:
            pass
    return wildcard_path

def get_wildcard_dirs():
    """Return wildcard search roots in precedence order."""
    roots = [get_wildcard_dir(), PLUGIN_WILDCARD_DIR]
    unique_roots = []
    seen = set()
    for root in roots:
        real_root = os.path.realpath(root)
        if real_root not in seen:
            seen.add(real_root)
            unique_roots.append(real_root)
    return unique_roots

def _normalize_wildcard_name(wildcard_name):
    wildcard_name = str(wildcard_name).strip().replace('\\', '/')
    if wildcard_name.endswith('.txt'):
        wildcard_name = wildcard_name[:-4]
    wildcard_name = wildcard_name.strip('/')

    if not wildcard_name or os.path.isabs(wildcard_name):
        return None
    if re.search(r'[<>:"|?*\x00-\x1f]', wildcard_name):
        return None

    parts = wildcard_name.split('/')
    if any(part in {"", ".", ".."} for part in parts):
        return None

    return "/".join(parts)

def _is_within_directory(path, base_directory):
    try:
        base_directory = os.path.realpath(base_directory)
        path = os.path.realpath(path)
        return os.path.commonpath([path, base_directory]) == base_directory
    except (OSError, ValueError):
        return False

def resolve_wildcard_path(wildcard_name):
    normalized_name = _normalize_wildcard_name(wildcard_name)
    if normalized_name is None:
        return None

    relative_parts = normalized_name.split('/')
    for root in get_wildcard_dirs():
        candidate = os.path.realpath(os.path.join(root, *relative_parts) + ".txt")
        # CRITICAL: wildcard names are workflow-controlled; never allow traversal outside roots.
        if _is_within_directory(candidate, root) and os.path.exists(candidate):
            return candidate

    return None

def get_all_wildcards():
    """
    Scan for .txt files in all configured wildcard directories.
    """
    files_list = set()
    for wildcards_path in get_wildcard_dirs():
        if os.path.exists(wildcards_path):
            for root, dirs, files in os.walk(wildcards_path):
                dirs[:] = [d for d in dirs if d not in {".", ".."}]
                for file in files:
                    if file.endswith('.txt'):
                        full_path = os.path.join(root, file)
                        rel_path = os.path.relpath(full_path, wildcards_path)
                        clean_name = os.path.splitext(rel_path)[0].replace('\\', '/')
                        normalized_name = _normalize_wildcard_name(clean_name)
                        if normalized_name:
                            files_list.add(normalized_name)
    return sorted(files_list)

# CRITICAL: the depth limit bounds chain length only, not fan-out. A file such as
# loop.txt holding {__loop__|__loop__} makes every level re-expand the tokens a deeper
# level returned literally, so work and output grow geometrically and hang the worker.
# One budget per top-level call is charged for every lookup, choice and inserted
# character; do not make it per level or skip charging misses.
MAX_WILDCARD_EXPANSIONS = 1000
MAX_WILDCARD_EXPANSION_CHARS = 65536


class _ExpansionBudget:
    """Shared limits for one top-level expansion; exhaustion is permanent."""

    __slots__ = ("steps", "chars", "misses", "exhausted")

    def __init__(self):
        self.steps = MAX_WILDCARD_EXPANSIONS
        self.chars = MAX_WILDCARD_EXPANSION_CHARS
        self.misses = MAX_WILDCARD_EXPANSIONS  # underscore names whose lookup finds nothing
        self.exhausted = False

    def take_step(self):
        if self.exhausted or self.steps < 1:
            self.exhausted = True
            return False
        self.steps -= 1
        return True

    def take_chars(self, text):
        if self.exhausted or len(text) > self.chars:
            self.exhausted = True
            return False
        self.chars -= len(text)
        return True


def process_random_options(text, seed, recursion_depth=0, *, _budget=None):
    """Handle {option1|option2} syntax."""
    if recursion_depth > 10:
        return text
    budget = _budget if _budget is not None else _ExpansionBudget()
    rng = random.Random(seed)

    def replace_options(match):
        if not budget.take_step():
            return match.group(0)
        options = [opt.strip() for opt in match.group(1).split('|')]
        if not options: return ""
        selected = rng.choice(options)
        if not budget.take_chars(selected):
            return match.group(0)

        if '__' in selected or '{' in selected:
            return process_wildcard_syntax(
                selected,
                seed + 1,
                recursion_depth=recursion_depth + 1,
                _budget=budget,
            )
        return selected

    return re.sub(r'\{([^{}]+)\}', replace_options, text)

def _read_wildcard_lines(wildcard_name):
    """The usable lines of a wildcard file, or an empty list when there is nothing to choose from."""
    try:
        file_path = resolve_wildcard_path(wildcard_name)
        if not file_path:
            return []
        with open(file_path, 'r', encoding='utf-8') as f:
            return [line.strip() for line in f.readlines() if line.strip()]
    except (OSError, ValueError):  # unreadable or not UTF-8; recursion stays outside this guard
        return []


def find_and_replace_wildcards(prompt, offset_seed, debug=False, recursion_depth=0, *, _budget=None):
    """Handle __wildcard__ syntax."""
    if recursion_depth > 10:
        return prompt
    budget = _budget if _budget is not None else _ExpansionBudget()

    wildcard_count = 0

    def choose(lines, literal):
        nonlocal wildcard_count
        match_seed = offset_seed + wildcard_count
        match_rng = random.Random(match_seed)
        selected = match_rng.choice(lines)
        if not budget.take_chars(selected):
            return literal

        wildcard_count += 1

        if '__' in selected or '{' in selected:
            return process_wildcard_syntax(selected, match_seed, debug, recursion_depth + 1, _budget=budget)
        return selected

    def replace_plain(wildcard_name):
        """A name without an underscore takes its markers whether or not it expands."""
        literal = f"__{wildcard_name}__"
        if not budget.take_step():
            return literal
        lines = _read_wildcard_lines(wildcard_name)
        return choose(lines, literal) if lines else literal

    def replace_underscored(wildcard_name):
        """Returns None, so that nothing is taken, when there is no file to expand."""
        if budget.exhausted or budget.misses < 1 or _normalize_wildcard_name(wildcard_name) is None:
            return None
        lines = _read_wildcard_lines(wildcard_name)
        if not lines:
            budget.misses -= 1
            return None
        literal = f"__{wildcard_name}__"
        return choose(lines, literal) if budget.take_step() else literal

    pieces = []
    done = position = 0
    while True:
        opening = prompt.find("__", position)
        if opening < 0:
            break
        start = opening + 2
        if start >= len(prompt) or prompt[start] in "_\\/":
            position = opening + 1
            continue
        closing = prompt.find("__", start + 1)
        if closing < 0:
            break
        name = prompt[start:closing]
        replacement = replace_underscored(name) if "_" in name else replace_plain(name)
        if replacement is None:
            # CRITICAL: leave the closing marker: it may open the next name, as in "__a_b c__color__".
            # A miss is counted apart from the budget, or output near the limit would change.
            position = start
            continue
        pieces.append(prompt[done:opening])
        pieces.append(replacement)
        done = position = closing + 2
    pieces.append(prompt[done:])
    return "".join(pieces)

def process_wildcard_syntax(text, seed, debug=False, recursion_depth=0, *, _budget=None):
    """Main processing pipeline."""
    if recursion_depth > 10: # 防止無限迴圈
        return text
    if not text:
        return ""
    budget = _budget if _budget is not None else _ExpansionBudget()
    if budget.exhausted:
        return text

    text = process_random_options(text, seed, recursion_depth=recursion_depth, _budget=budget)
    text = find_and_replace_wildcards(text, seed, debug, recursion_depth, _budget=budget)
    return text


class WildcardsNode:
    """
    Wildcards Node: 
    支援 '{a|b}' 隨機選擇與 '__file__' 通配符語法。
    提供文字輸入框與檔案下拉選單，兩者可混合使用。
    """
    RETURN_TYPES = ('STRING',)
    FUNCTION = 'process'
    CATEGORY = "ComfyUI Text Processor"
    DESCRIPTION = "Expands wildcard files and inline random-choice syntax across seven prompt slots."
    SEARCH_ALIASES = ["wildcards", "dynamic prompt", "random prompt", "prompt mixer", "wildcard processor"]
    OUTPUT_TOOLTIPS = ("Combined prompt text after wildcard and random-choice expansion.",)

    @classmethod
    def INPUT_TYPES(cls):
        wildcard_files = get_all_wildcards()
        wildcard_options = ["None", "Random"] + wildcard_files
        
        return {
            "required": {
                "seed": ("INT", {
                    "default": 0,
                    "min": 0,
                    "max": 0xffffffffffffffff,
                    "tooltip": "Base seed for deterministic inline choices and wildcard selection.",
                }),
                "prompt_1": ("STRING", {
                    "multiline": True,
                    "dynamicPrompts": False,
                    "tooltip": "First prompt segment; supports {a|b} and __wildcard__ syntax.",
                }),
                "wildcard_1": (
                    wildcard_options,
                    {"tooltip": "Optional wildcard file appended to the first prompt segment."},
                ),
                "prompt_2": ("STRING", {
                    "multiline": True,
                    "dynamicPrompts": False,
                    "tooltip": "Second prompt segment; supports {a|b} and __wildcard__ syntax.",
                }),
                "wildcard_2": (
                    wildcard_options,
                    {"tooltip": "Optional wildcard file appended to the second prompt segment."},
                ),
                "prompt_3": ("STRING", {
                    "multiline": True,
                    "dynamicPrompts": False,
                    "tooltip": "Third prompt segment; supports {a|b} and __wildcard__ syntax.",
                }),
                "wildcard_3": (
                    wildcard_options,
                    {"tooltip": "Optional wildcard file appended to the third prompt segment."},
                ),
                "prompt_4": ("STRING", {
                    "multiline": True,
                    "dynamicPrompts": False,
                    "tooltip": "Fourth prompt segment; supports {a|b} and __wildcard__ syntax.",
                }),
                "wildcard_4": (
                    wildcard_options,
                    {"tooltip": "Optional wildcard file appended to the fourth prompt segment."},
                ),
                "prompt_5": ("STRING", {
                    "multiline": True,
                    "dynamicPrompts": False,
                    "tooltip": "Fifth prompt segment; supports {a|b} and __wildcard__ syntax.",
                }),
                "wildcard_5": (
                    wildcard_options,
                    {"tooltip": "Optional wildcard file appended to the fifth prompt segment."},
                ),
                "prompt_6": ("STRING", {
                    "multiline": True,
                    "dynamicPrompts": False,
                    "tooltip": "Sixth prompt segment; supports {a|b} and __wildcard__ syntax.",
                }),
                "wildcard_6": (
                    wildcard_options,
                    {"tooltip": "Optional wildcard file appended to the sixth prompt segment."},
                ),
                "prompt_7": ("STRING", {
                    "multiline": True,
                    "dynamicPrompts": False,
                    "tooltip": "Seventh prompt segment; supports {a|b} and __wildcard__ syntax.",
                }),
                "wildcard_7": (
                    wildcard_options,
                    {"tooltip": "Optional wildcard file appended to the seventh prompt segment."},
                ),
            }
        }
    
    def process(self, seed, **kwargs):
        offsets = [0, 144, 245, 283, 483, 747, -969]
        final_parts = []
        
        for i in range(1, 8):
            prompt_key = f"prompt_{i}"
            wildcard_key = f"wildcard_{i}"
            
            prompt_text = kwargs.get(prompt_key, "")
            wildcard_selection = kwargs.get(wildcard_key, "None")
            
            current_seed = seed + offsets[(i-1) % len(offsets)]
            
            processed_text = process_wildcard_syntax(prompt_text, current_seed)
            
            wildcard_text = ""
            if wildcard_selection != "None":
                wc_seed = current_seed + 5 
                rng = random.Random(wc_seed)
                
                target = wildcard_selection
                if target == "Random":
                    all_files = get_all_wildcards()
                    if all_files:
                        target = rng.choice(all_files)
                    else:
                        target = None
                
                if target:
                    dummy = f"__{target}__"
                    wildcard_text = process_wildcard_syntax(dummy, wc_seed)
            
            combined = f"{processed_text} {wildcard_text}".strip()
            if combined:
                final_parts.append(combined)
        
        return (" ".join(final_parts),)


NODE_CLASS_MAPPINGS = {
    "WildcardsNode": WildcardsNode
}

NODE_DISPLAY_NAME_MAPPINGS = {
    "WildcardsNode": "Wildcards Processor"
}
