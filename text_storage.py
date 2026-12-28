import os
import json
import time
import re
import glob
import shutil
import uuid
from datetime import datetime
from importlib import import_module


PLUGIN_STORAGE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "text_storage")
USER_STORAGE_SUBDIR = os.path.join("ComfyUI_Text_Processor", "text_storage")


def _resolve_user_storage_dir():
    try:
        folder_paths = import_module("folder_paths")
        get_user_directory = getattr(folder_paths, "get_user_directory", None)
        if callable(get_user_directory):
            user_dir = get_user_directory()
            if user_dir:
                return os.path.join(user_dir, USER_STORAGE_SUBDIR)
    except Exception:
        pass
    return None

def _read_store(json_file):
    """Returns (entries, state): "ok", "missing", "damaged" or "unreadable"."""
    try:
        # utf-8-sig: a file saved by Notepad with a byte-order mark is intact.
        with open(json_file, "r", encoding="utf-8-sig") as f:
            data = json.load(f)
    except FileNotFoundError:
        # Not os.path.exists: it also says False when stat fails, and a save would then replace the file.
        return {}, "missing"
    except OSError:
        return {}, "unreadable"
    except (ValueError, RecursionError):  # invalid JSON, wrong encoding, nested too deep
        return {}, "damaged"
    if not isinstance(data, dict):
        return {}, "damaged"
    return data, "ok"


def _replace_when_free(source, target):
    """os.replace, retried for about a second: on Windows a reader can hold the target for a moment."""
    for _attempt in range(19):
        try:
            os.replace(source, target)
            return
        except PermissionError:
            time.sleep(0.05)
    os.replace(source, target)


def _write_text_safely(path, text):
    """Writes text so that the old file stays whole unless the new one is complete."""
    # CRITICAL: never open the target itself with "w". That empties it at once, so a full disk, a crash or
    # an unencodable character leaves an empty file, and the user's entries are gone.
    target = os.path.realpath(path)  # write through a link, so that the link stays
    try:
        os.stat(target)
        exists = True
    except FileNotFoundError:
        exists = False  # any other error passes on: a file that cannot be examined is not replaced
    if exists and not os.access(target, os.W_OK):
        # os.replace would overwrite a read-only file on Linux and macOS.
        raise PermissionError(f"Text Storage file is read-only: {os.path.basename(target)}")

    # A short name of its own that does not end in .txt, which would list it as an entry.
    temporary = os.path.join(os.path.dirname(target), f".ts-{uuid.uuid4().hex[:16]}.tmp")
    created = False
    try:
        with open(temporary, "x", encoding="utf-8") as f:
            created = True
            if exists:
                shutil.copymode(target, temporary)  # before the content: a private file stays private
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        _replace_when_free(temporary, target)
        created = False
    finally:
        if created:
            try:
                os.remove(temporary)
            except OSError:
                pass


def _set_damaged_aside(json_file):
    """Renames a damaged JSON file and returns its new name, or None when that fails."""
    target = os.path.realpath(json_file)
    stem = os.path.join(
        os.path.dirname(target),
        f"{os.path.basename(json_file)}.damaged-{datetime.now():%Y%m%d-%H%M%S}",
    )
    name, counter = stem, 1
    try:
        while True:
            try:
                # CRITICAL: claim the name first. Renaming onto an existing file silently replaces it on
                # Linux and macOS, which would destroy an earlier damaged copy.
                with open(name, "x"):
                    break
            except FileExistsError:
                counter += 1
                name = f"{stem}-{counter}"
    except OSError:
        return None
    try:
        _replace_when_free(target, name)
    except OSError:
        try:
            os.remove(name)  # the empty placeholder
        except OSError:
            pass
        return None
    return os.path.basename(name)


class SimpleFileLock:

    def __init__(self, lock_file, timeout=10, delay=0.05):
        self.lock_file = lock_file + ".lock"
        self.timeout = timeout
        self.delay = delay

    def __enter__(self):
        start_time = time.time()
        while True:
            try:
                fd = os.open(self.lock_file, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.close(fd)
                return self
            except FileExistsError:
                if time.time() - start_time >= self.timeout:
                    print(f"[TextStorage] Error: Could not acquire lock for {self.lock_file} after {self.timeout}s.")
                    try:
                        os.remove(self.lock_file)
                    except OSError:
                        pass
                    start_time = time.time()
                time.sleep(self.delay)

    def __exit__(self, exc_type, exc_val, exc_tb):
        try:
            if os.path.exists(self.lock_file):
                os.remove(self.lock_file)
        except OSError:
            pass

class TextStorageHandler:
    storage_version = 0
    
    def __init__(self):
        self.legacy_storage_dir = PLUGIN_STORAGE_DIR
        self.storage_dir = _resolve_user_storage_dir() or self.legacy_storage_dir
        self.json_file = os.path.join(self.storage_dir, "text_storage.json")
        self.legacy_json_file = os.path.join(self.legacy_storage_dir, "text_storage.json")
        self._ensure_storage_exists()

    def _storage_dirs(self):
        dirs = []
        for storage_dir in [getattr(self, "storage_dir", None), getattr(self, "legacy_storage_dir", None)]:
            if not storage_dir:
                continue
            real_dir = os.path.realpath(storage_dir)
            if real_dir not in dirs:
                dirs.append(real_dir)
        return dirs

    def _json_file_for_dir(self, storage_dir):
        if os.path.realpath(storage_dir) == os.path.realpath(getattr(self, "storage_dir", "")):
            return self.json_file
        return os.path.join(storage_dir, "text_storage.json")
    
    def _is_within_directory(self, path, base_directory):
        try:
            base_dir = os.path.realpath(base_directory)
            target = os.path.realpath(path)
            return os.path.commonpath([target, base_dir]) == base_dir
        except (OSError, ValueError):
            return False

    def _ensure_storage_exists(self):
        os.makedirs(self.storage_dir, exist_ok=True)
        if not os.path.exists(self.json_file):
            with SimpleFileLock(self.json_file):
                try:
                    # Exclusive mode: the first creation can never replace a file that is there after all.
                    with open(os.path.realpath(self.json_file), 'x', encoding='utf-8') as f:
                        json.dump({}, f, indent=2)
                except FileExistsError:
                    pass

    def _sanitize_filename(self, name):
        return re.sub(r'[\\/?:|"<>]+', "", name).strip()

    def _load_json_file(self, json_file):
        """The entries for listing and reading; a damaged or unreadable file has none."""
        return _read_store(json_file)[0]

    def load_json_data(self):
        return self._load_json_file(self.json_file)

    def get_all_keys(self):
        keys = set()
        for storage_dir in self._storage_dirs():
            json_data = self._load_json_file(self._json_file_for_dir(storage_dir))
            keys.update(json_data.keys())

            txt_files = glob.glob(os.path.join(storage_dir, "*.txt"))
            for f in txt_files:
                filename = os.path.basename(f)
                name_without_ext = os.path.splitext(filename)[0]
                keys.add(name_without_ext)
            
        return sorted(list(keys))

    def read_content(self, key):
        if not isinstance(key, str) or not key:
            return ""
        safe_name = key
        allow_txt_lookup = (
            safe_name not in {".", ".."}
            and "/" not in safe_name
            and "\\" not in safe_name
            and not os.path.isabs(safe_name)
        )
        for storage_dir in self._storage_dirs():
            if allow_txt_lookup:
                txt_path = os.path.join(storage_dir, f"{safe_name}.txt")
                if self._is_within_directory(txt_path, storage_dir) and os.path.exists(txt_path):
                    try:
                        with open(txt_path, 'r', encoding='utf-8') as f:
                            print(f"[TextReader] Loaded from TXT: {safe_name}.txt")
                            return f.read()
                    except Exception as e:
                        print(f"[TextReader] Error reading txt: {e}")

            json_data = self._load_json_file(self._json_file_for_dir(storage_dir))
            if key in json_data:
                print(f"[TextReader] Loaded from JSON key: {key}")
                return json_data[key]
        return ""

    def _parse_time_tags(self, pattern):
        if "%" in pattern:
            try:
                now = datetime.now()
                return now.strftime(pattern)
            except Exception:
                return pattern
        return pattern

    def resolve_naming_conflict(self, pattern, existing_keys):
        base_name = self._parse_time_tags(pattern)
        
        match = re.search(r"(\*+)", base_name)
        if match:
            star_group = match.group(1)
            width = len(star_group)
            
            counter = 1
            while True:
                number_str = str(counter).zfill(width)
                candidate = base_name.replace(star_group, number_str, 1)
                
                if candidate not in existing_keys:
                    return candidate
                counter += 1
        else:
            if base_name not in existing_keys:
                return base_name
            counter = 1
            while f"{base_name}_{counter}" in existing_keys:
                counter += 1
            return f"{base_name}_{counter}"

    def save_text(self, prefix, name, content, mode="add", storage_format="json"):
        if not name and not prefix:
            print("[TextStorage] Error: No name or prefix provided.")
            return

        raw_full_name = f"{prefix}{name}"
        clean_pattern = self._sanitize_filename(raw_full_name)
        if not clean_pattern or clean_pattern in {".", ".."}:
            print("[TextStorage] Error: Invalid or empty entry name.")
            return

        with SimpleFileLock(self.json_file, timeout=10):
            
            current_keys = self.get_all_keys()
            final_name = clean_pattern

            if mode == "delete":
                target_name = clean_pattern
                deleted = False

                for storage_dir in self._storage_dirs():
                    txt_path = os.path.join(storage_dir, f"{target_name}.txt")
                    if os.path.exists(txt_path):
                        try:
                            os.remove(txt_path)
                            print(f"[TextStorage] Deleted file: {target_name}.txt")
                            deleted = True
                        except Exception as e:
                            print(f"[TextStorage] Error deleting txt: {e}")

                    json_file = self._json_file_for_dir(storage_dir)
                    data = self._load_json_file(json_file)
                    if target_name in data:
                        del data[target_name]
                        _write_text_safely(json_file, json.dumps(data, indent=2))
                        print(f"[TextStorage] Deleted key from JSON: {target_name}")
                        deleted = True
                
                if not deleted:
                    print(f"[TextStorage] Warning: '{target_name}' not found.")

            else:
                if mode == "add":
                    final_name = self.resolve_naming_conflict(clean_pattern, current_keys)
                    if final_name != clean_pattern.replace("*", "1"): 
                        print(f"[TextStorage] Auto-named: '{final_name}'")
                else:
                    temp_name = self._parse_time_tags(clean_pattern)
                    match = re.search(r"(\*+)", temp_name)
                    if match:
                        width = len(match.group(1))
                        final_name = temp_name.replace(match.group(1), "1".zfill(width), 1)
                    else:
                        final_name = temp_name
                    print(f"[TextStorage] Overwriting: '{final_name}'")

                if storage_format == "txt":
                    txt_path = os.path.join(self.storage_dir, f"{final_name}.txt")
                    _write_text_safely(txt_path, content)
                    print(f"[TextStorage] Saved to TXT: {final_name}.txt")
                    
                else: # json
                    # CRITICAL: a file that cannot be read is not an empty file. Treating it as one and
                    # saving deletes all the user's entries.
                    data, state = _read_store(self.json_file)
                    if state == "unreadable":
                        print("[TextStorage] Warning: text_storage.json cannot be read; nothing was saved.")
                        return
                    if state == "damaged":
                        kept = _set_damaged_aside(self.json_file)
                        if kept is None:
                            print("[TextStorage] Warning: text_storage.json is damaged and cannot be renamed; "
                                  "nothing was saved.")
                            return
                        print(f"[TextStorage] Warning: text_storage.json was damaged. It is kept as {kept}; "
                              "a new file is started.")
                    data[final_name] = content
                    _write_text_safely(self.json_file, json.dumps(data, indent=2))
                    print(f"[TextStorage] Saved to JSON: {final_name}")

        TextStorageHandler.storage_version += 1


class TextStorageReader:
    def __init__(self):
        self.handler = TextStorageHandler()
    @classmethod
    def INPUT_TYPES(cls):
        handler = TextStorageHandler()
        keys = handler.get_all_keys()
        if not keys:
            keys = ["No texts saved yet"]
        return {
            "required": {
                "text_key": (
                    sorted(keys),
                    {"tooltip": "Saved Text Storage entry to read."},
                )
            }
        }
    RETURN_TYPES = ("STRING",)
    RETURN_NAMES = ("text_content",)
    FUNCTION = "read_text"
    CATEGORY = "ComfyUI Text Processor"
    DESCRIPTION = "Reads saved text entries from the Text Storage JSON or TXT store."
    SEARCH_ALIASES = ["text storage reader", "read saved text", "load text", "clipboard reader"]
    OUTPUT_TOOLTIPS = ("Stored text content for the selected key.",)
    @classmethod
    def IS_CHANGED(cls, **kwargs):
        return TextStorageHandler.storage_version
    def read_text(self, text_key):
        if text_key == "No texts saved yet": return ("",)
        return (self.handler.read_content(text_key),)

class TextStorageWriter:
    def __init__(self):
        self.handler = TextStorageHandler()
    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "text_input": ("STRING", {
                    "multiline": True,
                    "forceInput": True,
                    "tooltip": "Text to store and pass through; Delete mode ignores its content.",
                }),
                "filename_prefix": ("STRING", {
                    "default": "",
                    "tooltip": "Optional prefix added before the saved entry name.",
                }),
                "save_name": ("STRING", {
                    "default": "My_Data",
                    "tooltip": "Logical name of the entry to add, overwrite, or delete.",
                }),
                "mode": (
                    ["Add New (Auto Rename)", "Overwrite Existing", "Delete"],
                    {"tooltip": "Add with collision-safe renaming, overwrite the named entry, or delete it."},
                ),
                "storage_format": (
                    ["json", "txt"],
                    {
                        "default": "json",
                        "tooltip": "Store the entry in the JSON collection or as an individual text file.",
                    },
                ),
            }
        }
    RETURN_TYPES = ("STRING",)
    RETURN_NAMES = ("passthrough_text",)
    OUTPUT_NODE = True
    FUNCTION = "write_text"
    CATEGORY = "ComfyUI Text Processor"
    DESCRIPTION = "Writes, overwrites, auto-renames, or deletes text entries in Text Storage."
    SEARCH_ALIASES = ["text storage writer", "save text", "write text", "clipboard writer"]
    OUTPUT_TOOLTIPS = ("Passthrough copy of the text input.",)
    def write_text(self, text_input, filename_prefix, save_name, mode, storage_format):
        action = "add"
        if mode == "Overwrite Existing": action = "overwrite"
        elif mode == "Delete": action = "delete"
        self.handler.save_text(filename_prefix, save_name, text_input, action, storage_format)
        return (text_input,)

NODE_CLASS_MAPPINGS = {
    "TextStorageReader": TextStorageReader,
    "TextStorageWriter": TextStorageWriter
}
NODE_DISPLAY_NAME_MAPPINGS = {
    "TextStorageReader": "Text Storage (Reader)",
    "TextStorageWriter": "Text Storage (Writer)"
}
