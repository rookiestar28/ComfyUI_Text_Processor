"""Which image files a workflow may read: ComfyUI's input, output and temp folders, plus the folders that the
person at the machine names in image_folders.txt beside this module or in one environment variable."""

from __future__ import annotations

import hashlib
import logging
import ntpath
import os
import posixpath
import re
from collections.abc import Callable

logger = logging.getLogger(__name__)

# CRITICAL: only two sources add folders, both written by the person at the machine and never by a request: the
# variable, read once at import, and the list file in this pack's own folder, read at every request. Do not move
# the list into a node option (the request that names a path would also grant it), into extra_model_paths.yaml
# (ComfyUI then lists and serves every file there), into the user folder (POST /userdata can overwrite it), into
# text_storage/ (this pack writes there) or into web/ (ComfyUI serves it).
VARIABLE = "TEXT_PROCESSOR_IMAGE_FOLDERS"
LIST_NAME = "image_folders.txt"
LIST_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), LIST_NAME)
_LIST_LIMIT = 64 * 1024

_ENTRY_PROBLEMS = {
    "device": "has a \\\\?\\ or \\\\.\\ name; that entry is ignored.",
    "name": "has an entry that is not a plain folder name; it is ignored.",
    "relative": "has an entry that is not an absolute folder; it is ignored.",
    "root": "names a whole drive or the file system root; that entry is ignored.",
}
_FILE_PROBLEMS = {
    "encoding": "is not UTF-8 text; no folder is taken from it.",
    "large": "is larger than 64 KiB; no folder is taken from it.",
    "unreadable": "cannot be read; no folder is taken from it.",
}


class FolderRefused(Exception):
    """One answer for a refused, missing or unreadable name, so it cannot tell which files exist."""


def _is_device_name(name: str) -> bool:
    """True for the Windows forms that switch off the normal meaning of a path."""
    return os.name == "nt" and name.replace("/", "\\").startswith(("\\\\?\\", "\\\\.\\"))


def _has_dot_only_part(name: str) -> bool:
    # Windows drops trailing dots and spaces, so ".. " and "..." must not count as ordinary names.
    return any(part not in ("", ".") and not part.strip(" .") for part in re.split(r"[\\/]", name))


def is_refused_by_text(name: str) -> bool:
    """True for every name whose text alone leads out of its folder; needs no file-system call."""
    if "\0" in name or name[:1] in ("/", "\\") or ntpath.splitdrive(name)[0]:
        return True
    if os.name == "nt" and ":" in name:
        return True  # alternate data stream
    return _has_dot_only_part(name)


def _is_absolute(name: str) -> bool:
    """A drive letter with a root, or a share with host and folder, on Windows; a leading / elsewhere.

    One own rule, not os.path.isabs: its answer for a name such as \\x changed in Python 3.13.
    """
    if os.name != "nt":
        return name.startswith("/")
    drive, rest = ntpath.splitdrive(name)
    if drive[1:2] == ":":
        return rest[:1] in ("\\", "/")
    parts = name.replace("/", "\\").split("\\")
    return len(parts) >= 4 and parts[:2] == ["", ""] and all(parts[2:4])


def _check_text(name: str) -> None:
    """Refuses, by text alone, every name that must not reach a file-system call."""
    if not name or "\0" in name or _is_device_name(name) or _has_dot_only_part(name):
        raise FolderRefused
    if os.name == "nt":
        drive, rest = ntpath.splitdrive(name)
        # A colon after the drive names a stream; "D:x" and "\x" depend on the current drive or folder.
        if ":" in rest or ((drive or rest[:1] in ("\\", "/")) and not _is_absolute(name)):
            raise FolderRefused


def _unquote(text: str) -> str:
    """Drops white space and one pair of quotes that encloses the whole text."""
    text = text.strip()
    if len(text) >= 2 and text[0] in "\"'" and text[-1] == text[0] and text[0] not in text[1:-1]:
        text = text[1:-1].strip()
    return text


def _usable_folders(entries: list[str]) -> tuple[tuple[str, ...], set[str]]:
    """The entries that may count as folders, and the kinds of problem of the others. One rule for both sources."""
    rules = ntpath if os.name == "nt" else posixpath
    folders: list[str] = []
    problems: set[str] = set()
    for entry in entries:
        if _is_device_name(entry):
            problems.add("device")
        elif not _is_absolute(entry):
            problems.add("relative")
        else:
            folder = rules.normpath(entry)
            drive, rest = rules.splitdrive(folder)
            # A share has a drive part without a colon, so its root stays a normal choice.
            if not rest.strip("\\/") and (os.name != "nt" or drive[1:2] == ":"):
                problems.add("root")
                continue
            try:
                # CRITICAL: comparing the text with the root is not enough. Windows reads C:\..., C:\. . and
                # C:\::$INDEX_ALLOCATION as C:\, which would open the whole drive.
                _check_text(folder)
            except FolderRefused:
                problems.add("name")
            else:
                folders.append(folder)
    return tuple(folders), problems


def _warn(source: str, problems: set[str], texts: dict[str, str]) -> None:
    """One warning per kind of problem, without any path or line."""
    for problem in sorted(problems):
        logger.warning(f"[Text Processor] {source} {texts[problem]}")


def _registered_folders(value: str) -> tuple[str, ...]:
    """The usable entries of the variable."""
    entries = []
    for entry in _unquote(value).split(os.pathsep):
        entry = _unquote(entry.strip().strip('"'))
        if entry:
            entries.append(entry)
    folders, problems = _usable_folders(entries)
    _warn(VARIABLE, problems, _ENTRY_PROBLEMS)
    return folders


_REGISTERED_FOLDERS: tuple[str, ...] = _registered_folders(os.environ.get(VARIABLE, ""))


def _read_list() -> tuple[bytes, str | None]:
    """The bytes of the list file, or the kind of failure. A missing file is an empty one."""
    try:
        with open(LIST_FILE, "rb") as stream:
            data = stream.read(_LIST_LIMIT + 1)
    except FileNotFoundError:
        return b"", None
    except OSError:
        return b"", "unreadable"
    return data, "large" if len(data) > _LIST_LIMIT else None


# What was last warned about, so that an unchanged problem warns once. It never holds folders.
_warned_state: tuple[str | None, bytes] | None = None


def _listed_folders() -> tuple[str, ...]:
    """The usable folders of the list file as it is now.

    CRITICAL: never fall back to an earlier result, not after a failure either: a removed entry, or a removed
    file, must stop counting at once.
    """
    global _warned_state
    data, failure = _read_list()
    text = ""
    if failure is None:
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            failure = "encoding"
        if "\0" in text:  # UTF-16 without a byte order mark decodes as UTF-8
            failure = "encoding"
    if failure:
        folders: tuple[str, ...] = ()
        problems, texts = {failure}, _FILE_PROBLEMS
    else:
        # Not str.splitlines, which also splits at characters a folder name may hold.
        lines = (line.strip() for line in re.split(r"\r\n|\r|\n", text))
        entries = [_unquote(line) for line in lines if line and not line.startswith("#")]
        folders, problems = _usable_folders([entry for entry in entries if entry])
        texts = _ENTRY_PROBLEMS
    state = (failure, hashlib.sha256(data).digest()) if problems else None
    if state != _warned_state:
        _warned_state = state
        _warn(LIST_NAME, problems, texts)
    return folders


def _with_separator(path: str) -> str:
    path = os.path.normpath(path)
    return path if path.endswith(os.sep) else path + os.sep


def _contains(folder: str, path: str) -> bool:
    """True when path is folder or lies below it, compared by whole path parts."""
    # IMPORTANT: both end in a separator, so that the root of a share compares like any other folder.
    # os.path.join(share_root, "") adds none on Windows, and commonpath then raises for every file in it.
    folder, path = _with_separator(folder), _with_separator(path)
    try:
        # The path goes first: commonpath answers in its letter case, so normcase decides on Windows.
        common = os.path.commonpath((path, folder))
        return os.path.normcase(_with_separator(common)) == os.path.normcase(folder)
    except ValueError:  # another drive, or an absolute and a relative name
        return False


class AllowedFolders:
    """The folders allowed now. Make one per request: the list file is read at most once, when the folders are
    first asked for, and each real form is computed at most once."""

    def __init__(self) -> None:
        # Imported here and never bound at module level: a changed folder must be seen.
        import folder_paths

        comfy_folders = (
            folder_paths.get_input_directory(),
            folder_paths.get_output_directory(),
            folder_paths.get_temp_directory(),
        )
        self._fixed = tuple(os.path.abspath(folder) for folder in comfy_folders if folder) + _REGISTERED_FOLDERS
        self._folders: tuple[str, ...] | None = None
        self._real: dict[str, str | None] = {}

    @property
    def _written(self) -> tuple[str, ...]:
        # Read at first use and then kept: one request sees one state, and a name that its text alone refuses
        # causes no file access at all.
        if self._folders is None:
            self._folders = self._fixed + _listed_folders()
        return self._folders

    def _real_holds(self, folder: str, path: str) -> bool:
        if folder not in self._real:
            try:
                self._real[folder] = os.path.realpath(folder)
            except (OSError, ValueError):
                self._real[folder] = None  # one unreadable folder must not hide the others
        real = self._real[folder]
        return real is not None and _contains(real, path)

    def names(self, path: str) -> bool:
        """By text: real forms are asked only when no folder matches as written."""
        if any(_contains(folder, path) for folder in self._written):
            return True
        return any(self._real_holds(folder, path) for folder in self._written)

    def holds(self, real_path: str) -> bool:
        """Whether a path that is already real lies in the real form of an allowed folder."""
        # Folders that contain it as written are asked first, so an unrelated offline share is not asked.
        others = []
        for folder in self._written:
            if not _contains(folder, real_path):
                others.append(folder)
            elif self._real_holds(folder, real_path):
                return True
        return any(self._real_holds(folder, real_path) for folder in others)


def _candidate(text: str, allowed: AllowedFolders, working_directory: bool) -> str:
    """The path that the text means, chosen without a file-system call on a name that text refuses."""
    _check_text(text)
    if _is_absolute(text):
        # CRITICAL: compare by text before any file-system call on the name. On Windows, resolving or opening
        # a UNC name contacts that host, so a workflow could make this machine connect to it.
        if not allowed.names(text):
            raise FolderRefused
        return text

    import folder_paths

    # Do not replace this with folder_paths.get_annotated_filepath: the oldest supported Core does not keep
    # its result inside the folder.
    name, base = folder_paths.annotated_filepath(text)
    # CRITICAL: check what is left after the suffix again: ".. [input]" passes as a whole and leaves "..".
    if not name or is_refused_by_text(name):
        raise FolderRefused
    if base is None and working_directory:
        here = os.path.normpath(os.path.join(os.getcwd(), name))
        if allowed.names(here):
            return here  # saved values such as input/cats
    return os.path.join(folder_paths.get_input_directory() if base is None else base, name)


def _resolve(
    text: object,
    is_kind: Callable[[str], bool],
    working_directory: bool,
    allowed: AllowedFolders | None,
) -> str:
    if not isinstance(text, str):
        raise FolderRefused
    allowed = AllowedFolders() if allowed is None else allowed
    try:
        path = os.path.realpath(_candidate(text, allowed, working_directory))
        # This second check refuses links that lead out of the allowed folders.
        if allowed.holds(path) and is_kind(path):
            return path
    except (OSError, ValueError):
        pass
    raise FolderRefused


def resolve_folder(text: object, *, working_directory: bool = False, allowed: AllowedFolders | None = None) -> str:
    """The real path of an allowed folder, or FolderRefused."""
    if isinstance(text, str):
        text = _unquote(text)
    return _resolve(text, os.path.isdir, working_directory, allowed)


def resolve_file(text: object, *, allowed: AllowedFolders | None = None) -> str:
    """The real path of an allowed file, or FolderRefused. The text is not trimmed: a name may begin so."""
    return _resolve(text, os.path.isfile, False, allowed)


def is_allowed(path: str | os.PathLike[str], *, allowed: AllowedFolders | None = None) -> bool:
    """Whether an existing path really lies in an allowed folder."""
    allowed = AllowedFolders() if allowed is None else allowed
    try:
        return allowed.holds(os.path.realpath(path))
    except (OSError, ValueError):
        return False
