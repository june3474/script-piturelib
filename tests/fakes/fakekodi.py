"""Shared state behind the hand-written Kodi fakes (tasks T007, research R18).

The fake modules ``xbmc``, ``xbmcgui``, ``xbmcvfs``, ``xbmcaddon``, and ``xbmcplugin`` keep all
their state in :data:`state`. ``tests/conftest.py`` calls :func:`reset` before every test, so each
test starts from a fresh Kodi. Always reach the state as ``fakekodi.state``: :func:`reset` replaces
the object.

What the state models:

- ``special://`` roots mapped to per-test directories.
- A fake SMB tree: ``smb://host/share`` backed by a local directory. A path opens when it carries
  credentials, or when its server is in the password store; anything else fails (docs/poc.md, C2).
- Fake NFS exports: ``nfs://host/export`` backed by a local directory, opened without credentials
  (NFS has no user login). Other URL schemes are not modelled and fail loudly.
- Disconnected Sources, unreachable whatever the path carries.
- Locked and unshared picture Sources (T246), read from ``sources.xml`` on every call: a Source
  with ``<lockmode>`` is locked unless :attr:`State.unlocked_sources` names it. JSON-RPC
  ``Files.GetSources`` leaves locked ones out and ``Files.GetDirectory`` refuses a folder whose
  longest-matching picture Source is locked or not shared (Kodi 21.3 ``GetRootDirectory``,
  ``RemoteAccessAllowed``), Source paths matched without ASCII case as ``GetMatchingSource``
  does; ``xbmcvfs`` checks neither, as ``CFile`` does not.
- Addon setting values, seeded with the defaults from ``resources/settings.xml``.
- Window properties (home window 10000).
- The active window (``xbmcgui.getCurrentWindowId``, ``Window.IsActive``): only the windows of
  :data:`WINDOW_IDS`. A test moves it, for example from the ``on_wait`` hook as Kodi would while
  the addon waits.
- The dialog script (a queue of responses, consumed in call order) and the dialog call log.
- Progress dialog records, window layouts (with their default controls) and scripted window events.
- How many ``ListItem`` calls took Kodi's GUI lock.
- Executed builtins, plugin directory calls, and log lines.
- Kodi's abort signal: by default a flag every monitor reads; :meth:`State.raise_abort` instead
  signals only the monitors alive at that moment, as Kodi 21.3 does.
- Hooks for the current time (``time.time``) and the timezone (``TZ``, as Kodi sets it). A frozen
  clock can be moved by hand, or by a set duration per JSON-RPC call, per file opened and per
  ``xbmcvfs.exists`` call.
"""

from __future__ import annotations

import ast
import collections
import os
import re
import string
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import (
    TYPE_CHECKING,
    Callable,
    Literal,
    NamedTuple,
    Sequence,
    Type,
    Union,
)

if TYPE_CHECKING:
    import xbmc
    import xbmcgui

REPO_ROOT = Path(__file__).resolve().parents[2]
ADDON_ID = "script.picturelib"
SMB_HOST = "nas"
SMB_CREDENTIALS = "user:pw"

# Kodi window names and IDs (xbmc/guilib/WindowIDs.h, WindowTranslator.cpp) the fake models.
WINDOW_IDS = {
    "home": 10000,
    "pictures": 10002,
    "addonbrowser": 10040,
    "fullscreenvideo": 12005,
    "slideshow": 12007,
}

SettingValue = Union[bool, int, str]
WindowEvent = Callable[["xbmcgui.WindowXMLDialog"], None]
ControlClass = Type["xbmcgui.Control"]
CancelRule = Callable[[Sequence["ProgressUpdate"]], bool]

_SPECIAL_ROOTS = ("profile", "masterprofile", "home", "temp")
_SMB_URL = re.compile(
    r"^smb://(?:(?P<credentials>[^@/]*)@)?(?P<host>[^/:]+)(?::\d+)?/(?P<share>[^/]+)(?P<rest>/.*)?$",
    re.IGNORECASE,
)
_NFS_URL = re.compile(
    r"^nfs://(?P<host>[^/:@]+)(?::\d+)?/(?P<export>[^/]+)(?P<rest>/.*)?$", re.IGNORECASE
)
_CREDENTIALS = re.compile(r"^(?P<scheme>[A-Za-z][A-Za-z0-9+.-]*://)[^@/]*@")
_PO_FIELD = re.compile(r'^(msgctxt|msgid|msgstr) (".*")$')
_PO_CONTEXT = re.compile(r"^#(\d+)$")
_REAL_TIME = time.time
_ORIGINAL_TZ = os.environ.get("TZ")
_LOCK_CODE = "81dc9bdb52d04dc20036dbd8313ed055"  # Kodi stores the MD5 of the code ("1234")
_FALSE_WORDS = ("off", "no", "disabled", "false", "0")  # XMLUtils::GetBoolean
_URL_SAFE = frozenset("-._!()")  # CURL::Encode keeps ASCII letters, digits and these
_ASCII_LOWER = str.maketrans(string.ascii_uppercase, string.ascii_lowercase)  # ToLowerAscii


class Unreachable(OSError):
    """Raised by :func:`resolve` when Kodi could not open a path."""


class ProgressUpdate(NamedTuple):
    """What a progress dialog shows after one ``update`` call.

    Attributes:
        percent: The bar's percentage, or ``None`` when the bar is hidden.
        heading: The dialog heading.
        message: The dialog text.
    """

    percent: int | None
    heading: str
    message: str


class ProgressRecord:
    """The life of one progress dialog.

    Attributes:
        kind: ``"modal"`` for ``DialogProgress``, ``"background"`` for ``DialogProgressBG``.
        heading: The heading passed to ``create``.
        message: The message passed to ``create``.
        updates: One entry per ``update`` call, in call order.
        canceled: Whether the user has canceled (modal only; stays true once set).
        closed: Whether ``close`` was called.
    """

    def __init__(self, kind: str, heading: str, message: str) -> None:
        """Start the record of a dialog that was just created.

        Args:
            kind: ``"modal"`` or ``"background"``.
            heading: The heading passed to ``create``.
            message: The message passed to ``create``.
        """
        self.kind = kind
        self.heading = heading
        self.message = message
        self.updates: list[ProgressUpdate] = []
        self.canceled = False
        self.closed = False


class DialogCall(NamedTuple):
    """One call to an ``xbmcgui.Dialog`` method.

    Attributes:
        method: The method name, such as ``"yesno"``.
        args: The arguments by their Kodi parameter names.
    """

    method: str
    args: dict[str, object]


class PluginCall(NamedTuple):
    """One call to an ``xbmcplugin`` function.

    Attributes:
        function: The function name, such as ``"addDirectoryItem"``.
        args: The arguments by their Kodi parameter names.
    """

    function: str
    args: dict[str, object]


class Source(NamedTuple):
    """A picture Source created by :meth:`State.add_source`.

    Attributes:
        name: The Source name in ``sources.xml``.
        path: The Source path in ``sources.xml`` (with credentials for inline SMB).
        local_dir: The local directory holding the Source's files.
        lockmode: Whether the Source has a ``<lockmode>`` element (locked at Kodi start).
        allowsharing: The ``<allowsharing>`` text.
    """

    name: str
    path: str
    local_dir: Path
    lockmode: bool = False
    allowsharing: str = "true"


class SourceEntry(NamedTuple):
    """One ``<source>`` of ``<pictures>`` for :meth:`State.write_sources`.

    Attributes:
        name: The ``<name>``.
        paths: One ``<path>`` element each, as written.
        lockmode: Whether to write a ``<lockmode>`` element (with a lock code, as Kodi does).
        allowsharing: The ``<allowsharing>`` text; ``None`` writes no element.
    """

    name: str
    paths: tuple[str, ...]
    lockmode: bool = False
    allowsharing: str | None = "true"


class _KodiSource(NamedTuple):
    """A picture Source as Kodi holds it after loading ``sources.xml`` (``CMediaSource``).

    Attributes:
        name: The name.
        paths: The paths, ``special://`` kept, each ending with ``/``.
        locked: ``LOCK_STATE_LOCKED``: it has ``<lockmode>`` and was not unlocked.
        shared: ``m_allowSharing``.
    """

    name: str
    paths: tuple[str, ...]
    locked: bool
    shared: bool


def strip_credentials(path: str) -> str:
    """Remove ``user:pass@`` from a URL-style path, as Kodi's JSON-RPC does for SMB items.

    Args:
        path: Any path.

    Returns:
        The path without credentials.
    """
    return _CREDENTIALS.sub(r"\g<scheme>", path)


def _po_fields(block: str) -> dict[str, str]:
    """Collect the keyword fields of one ``.po`` entry, joining continuation lines.

    Args:
        block: One blank-line-separated entry.

    Returns:
        Keyword (``msgctxt``, ``msgid``, ``msgstr``) to its decoded text.
    """
    fields: dict[str, str] = {}
    keyword = ""
    for line in block.splitlines():
        match = _PO_FIELD.match(line)
        if match:
            keyword = match.group(1)
            fields[keyword] = str(ast.literal_eval(match.group(2)))
        elif keyword and line.startswith('"'):
            fields[keyword] += str(ast.literal_eval(line))
    return fields


def read_po(path: Path) -> dict[int, str]:
    """Read the numbered entries of a Kodi ``strings.po`` (for the fake ``xbmcaddon``).

    Args:
        path: The ``.po`` file (UTF-8).

    Returns:
        String ID to its ``msgid``.
    """
    strings: dict[int, str] = {}
    for block in re.split(r"\n[ \t]*\n", path.read_text(encoding="utf-8")):
        fields = _po_fields(block)
        context = _PO_CONTEXT.match(fields.get("msgctxt", ""))
        if context:
            strings[int(context.group(1))] = fields["msgid"]
    return strings


def _read_setting_defaults() -> dict[str, SettingValue]:
    """Read the typed defaults of the addon's settings from ``resources/settings.xml``.

    Returns:
        The default value of every boolean, integer, and string setting, by setting ID.
    """
    defaults: dict[str, SettingValue] = {}
    root = ET.parse(REPO_ROOT / "resources" / "settings.xml").getroot()
    for setting in root.iter("setting"):
        text = setting.findtext("default", default="")
        kind = setting.get("type")
        if kind == "boolean":
            defaults[setting.get("id", "")] = text == "true"
        elif kind == "integer":
            defaults[setting.get("id", "")] = int(text)
        elif kind == "string":
            defaults[setting.get("id", "")] = text
    return defaults


_SETTING_DEFAULTS = _read_setting_defaults()


class State:
    """Everything the fake Kodi remembers between calls. Tests reach it as the ``kodi`` fixture.

    Attributes:
        special: ``special://`` root name to its local directory.
        smb_shares: ``(host, share)`` (host lower-cased) to the local directory behind it.
        password_servers: Lower-cased host names with an entry in the password store.
        nfs_exports: ``(host, export)`` (host lower-cased) to the local directory behind it.
        disconnected: Paths of Sources that cannot be reached.
        settings: Addon setting values by ID, starting from the ``settings.xml`` defaults.
        window_properties: Window ID to its properties (keys lower-cased, as Kodi stores them).
        window_id: The active window, as Kodi's window manager has it (the top of the window
            history; dialogs are not windows): Home (10000) in a fresh Kodi.
        info_labels: Values ``xbmc.getInfoLabel`` returns.
        info_label_queries: Every ``xbmc.getInfoLabel`` info label, in call order, also the unset
            ones.
        regions: Values ``xbmc.getRegion`` returns, by id; none is declared, and an undeclared id
            answers ``""`` as Kodi does for an id it does not know.
        region_queries: Every ``xbmc.getRegion`` id, in call order, also the undeclared ones.
        conditions: Values ``xbmc.getCondVisibility`` returns, by condition. Only
            ``Window.IsMedia`` is declared, false (the Home window, where widgets load); any other
            condition fails until a test declares it.
        condition_queries: Every ``xbmc.getCondVisibility`` condition, in call order, also the
            undeclared ones (real Kodi takes the GUI lock for each).
        language: ``xbmc.getLanguage`` results by format constant.
        dialog_script: Scripted ``(method, response)`` pairs, consumed in call order.
        dialog_calls: Every ``Dialog`` call, in call order.
        progress: Every progress dialog created, in creation order.
        cancel_progress_when: Rule deciding when the user cancels a modal progress dialog. It
            sees the dialog's updates so far; once it returns true the dialog stays canceled.
        window_layouts: XML file name to a control class per control ID. The window builds each
            control as Kodi does, without the Python constructor.
        window_default_controls: XML file name to its ``<defaultcontrol>`` ID, the control Kodi
            focuses when the focus is lost; a window without one has Kodi's 0, no control (T179).
        window_events: Scripted user input for ``WindowXMLDialog.doModal``, consumed in order.
        windows: Every ``WindowXMLDialog`` created, in creation order.
        gui_lock_calls: How many ``ListItem`` calls took Kodi's GUI lock: every call of an item
            that is not offscreen, the constructor aside (T182).
        builtins: Every ``xbmc.executebuiltin`` command, in call order.
        plugin_calls: Every ``xbmcplugin`` call, in call order.
        log: Every ``xbmc.log`` call as ``(message, level)``.
        abort_requested: What every ``Monitor.abortRequested`` returns, whenever the monitor was
            created; :meth:`raise_abort` is the per-monitor alternative.
        on_wait: Called with the timeout on every ``Monitor.waitForAbort``.
        monitors: Every ``xbmc.Monitor`` created, in creation order.
        settings_opened: How many times ``Addon.openSettings`` was called.
        sources: Every Source added with :meth:`add_source`, in order.
        unlocked_sources: Names of the picture Sources with ``<lockmode>`` the user unlocked in
            this Kodi session (``LOCK_STATE_LOCK_BUT_UNLOCKED``); every other one is locked.
        jsonrpc_errors: JSON-RPC methods that answer Kodi's internal error (-32603) instead of a
            result, as a broken call would.
        kodi_settings: Kodi's own settings by ID, as ``Settings.GetSettingValue`` answers them;
            only ``pictures.generatethumbs`` is modelled, on as in a fresh Kodi.
        textures: Kodi's texture cache: texture ID to the art URL it holds a picture of.
        jsonrpc_seconds: How far every ``xbmc.executeJSONRPC`` call moves the frozen clock
            (:meth:`set_time`), as if Kodi took that long to answer; 0 leaves it.
        file_open_seconds: How far opening an ``xbmcvfs.File`` moves the frozen clock; 0 leaves it.
        exists_seconds: How far every ``xbmcvfs.exists`` call moves the frozen clock, found or
            not; 0 leaves it.
        stat_ids: ``(st_dev, st_ino)`` that ``xbmcvfs.Stat`` reports for a local file or folder
            (keyed by its resolved path, so also through every link to it) instead of the real
            ones, as another Kodi or server gives them: Kodi on Windows gives inode 0, an NFS
            export crossing into another file system gives another device.
    """

    def __init__(self, root: Path) -> None:
        """Create a fresh Kodi whose special folders live under ``root``.

        Args:
            root: An empty directory for this Kodi's files.
        """
        self.root = root
        self.special: dict[str, Path] = {}
        for name in _SPECIAL_ROOTS:
            self.special[name] = root / name
            self.special[name].mkdir(parents=True, exist_ok=True)
        self.smb_shares: dict[tuple[str, str], Path] = {}
        self.password_servers: set[str] = set()
        self.nfs_exports: dict[tuple[str, str], Path] = {}
        self.disconnected: list[str] = []
        self.settings: dict[str, SettingValue] = dict(_SETTING_DEFAULTS)
        self.window_properties: dict[int, dict[str, str]] = {}
        self.window_id = WINDOW_IDS["home"]
        self.info_labels: dict[str, str] = {}
        self.info_label_queries: list[str] = []
        self.regions: dict[str, str] = {}
        self.region_queries: list[str] = []
        self.conditions: dict[str, bool] = {"Window.IsMedia": False}
        self.condition_queries: list[str] = []
        self.language: dict[int, str] = {0: "en", 1: "eng", 2: "English"}
        self.dialog_script: collections.deque[tuple[str, object]] = collections.deque()
        self.dialog_calls: list[DialogCall] = []
        self.progress: list[ProgressRecord] = []
        self.cancel_progress_when: CancelRule | None = None
        self.window_layouts: dict[str, dict[int, ControlClass]] = {}
        self.window_default_controls: dict[str, int] = {}
        self.window_events: collections.deque[WindowEvent] = collections.deque()
        self.windows: list[xbmcgui.WindowXMLDialog] = []
        self.gui_lock_calls = 0
        self.builtins: list[str] = []
        self.plugin_calls: list[PluginCall] = []
        self.log: list[tuple[str, int]] = []
        self.abort_requested = False
        self.on_wait: Callable[[float], None] | None = None
        self.monitors: list[xbmc.Monitor] = []
        self.settings_opened = 0
        self.sources: list[Source] = []
        self.unlocked_sources: set[str] = set()
        self.jsonrpc_errors: set[str] = set()
        self.kodi_settings: dict[str, bool] = {"pictures.generatethumbs": True}
        self.textures: dict[int, str] = {}
        self.jsonrpc_seconds = 0.0
        self.file_open_seconds = 0.0
        self.exists_seconds = 0.0
        self.stat_ids: dict[Path, tuple[int, int]] = {}
        self._now: float | None = None

    def add_smb_share(self, host: str, share: str, local_dir: Path) -> None:
        """Serve ``smb://host/share`` from a local directory.

        Args:
            host: The server name.
            share: The share name.
            local_dir: The directory holding the share's files.
        """
        self.smb_shares[(host.lower(), share)] = local_dir

    def add_nfs_export(self, host: str, export: str, local_dir: Path) -> None:
        """Serve ``nfs://host/export`` from a local directory.

        Args:
            host: The server name.
            export: The export name (one path segment).
            local_dir: The directory holding the export's files.
        """
        self.nfs_exports[(host.lower(), export)] = local_dir

    def add_source(
        self,
        tree: dict[str, bytes],
        kind: Literal["local", "smb", "nfs"] = "local",
        credentials: Literal["inline", "store"] = "inline",
        name: str | None = None,
        lockmode: bool = False,
        allowsharing: str = "true",
    ) -> Source:
        """Create a picture Source: its files, and an entry in ``special://profile/sources.xml``.

        Args:
            tree: Relative file path (``/``-separated) to file content.
            kind: A local folder, an SMB share on server ``nas``, or an NFS export on server
                ``nas`` (``nfs://nas/<name>/``, no credentials).
            credentials: For SMB, put ``user:pw@`` in the path, or store the server's password.
            name: The Source name, also the folder and share name; ``pics<n>`` if ``None``.
            lockmode: Give the Source a ``<lockmode>``: it is locked until its name is in
                :attr:`unlocked_sources`.
            allowsharing: The ``<allowsharing>`` text.

        Returns:
            The Source.
        """
        name = name or f"pics{len(self.sources) + 1}"
        local_dir = self.root / "sources" / name
        for relative, content in tree.items():
            file = local_dir.joinpath(*relative.split("/"))
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(content)
        local_dir.mkdir(parents=True, exist_ok=True)
        path = f"{local_dir}/"
        if kind == "smb":
            self.add_smb_share(SMB_HOST, name, local_dir)
            if credentials == "store":
                self.store_password(SMB_HOST)
                path = f"smb://{SMB_HOST}/{name}/"
            else:
                path = f"smb://{SMB_CREDENTIALS}@{SMB_HOST}/{name}/"
        elif kind == "nfs":
            self.add_nfs_export(SMB_HOST, name, local_dir)
            path = f"nfs://{SMB_HOST}/{name}/"
        source = Source(name, path, local_dir, lockmode, allowsharing)
        self.sources.append(source)
        self.write_sources(
            *(SourceEntry(s.name, (s.path,), s.lockmode, s.allowsharing) for s in self.sources)
        )
        return source

    def write_sources(self, *entries: SourceEntry) -> None:
        """Replace ``special://profile/sources.xml`` with these picture Sources, as Kodi writes it.

        Kodi reads the file at start; the fake reads it on every call, so the new Sources apply
        at once.

        Args:
            *entries: The ``<source>`` elements of ``<pictures>``, in order.
        """
        root = ET.Element("sources")
        pictures = ET.SubElement(root, "pictures")
        ET.SubElement(pictures, "default", pathversion="1")
        for entry in entries:
            element = ET.SubElement(pictures, "source")
            ET.SubElement(element, "name").text = entry.name
            for path in entry.paths:
                ET.SubElement(element, "path", pathversion="1").text = path
            if entry.lockmode:
                ET.SubElement(element, "lockmode").text = "1"
                ET.SubElement(element, "lockcode").text = _LOCK_CODE
                ET.SubElement(element, "badpwdcount").text = "0"
            if entry.allowsharing is not None:
                ET.SubElement(element, "allowsharing").text = entry.allowsharing
        target = self.special["profile"] / "sources.xml"
        ET.ElementTree(root).write(target, encoding="utf-8", xml_declaration=True)

    def store_password(self, host: str) -> None:
        """Add a password-store entry for a server, opening all its shares without credentials.

        Args:
            host: The server name.
        """
        self.password_servers.add(host.lower())

    def disconnect(self, path: str) -> None:
        """Make a Source unreachable, with or without credentials.

        Args:
            path: The Source root (or any folder); everything at or under it fails.
        """
        self.disconnected.append(path)

    def script_dialog(self, method: str, response: object) -> None:
        """Queue the user's response to the next ``Dialog`` call.

        Args:
            method: The ``Dialog`` method expected next, such as ``"select"``.
            response: What that call returns.
        """
        self.dialog_script.append((method, response))

    def script_window(self, *events: WindowEvent) -> None:
        """Queue user input for open ``WindowXMLDialog`` windows.

        Args:
            *events: Callables that each act on the window that is open when they run.
        """
        self.window_events.extend(events)

    def set_time(self, epoch: float) -> None:
        """Freeze ``time.time`` at a moment until :func:`reset`, the next call, or :meth:`advance`.

        Product code must read the clock through ``time.time()`` for this to apply;
        ``time.localtime()`` without an argument still reads the real clock.

        Args:
            epoch: Seconds since the Unix epoch.
        """
        self._now = epoch
        time.time = lambda: epoch if self._now is None else self._now

    def advance(self, seconds: float) -> None:
        """Move the frozen clock forward, as if Kodi took that long.

        Args:
            seconds: How far to move it.

        Raises:
            RuntimeError: If the clock is not frozen with :meth:`set_time`.
        """
        if self._now is None:
            raise RuntimeError("advance needs a frozen clock: call set_time first")
        self._now += seconds

    def took(self, seconds: float) -> None:
        """Move the frozen clock for one Kodi call that takes time; nothing if it takes none.

        Args:
            seconds: The call's duration, such as :attr:`jsonrpc_seconds`.
        """
        if seconds:
            self.advance(seconds)

    def set_timezone(self, tz: str) -> None:
        """Change the process timezone the way Kodi does on POSIX (``TZ`` and ``tzset``).

        Args:
            tz: A ``TZ`` value, such as ``"KST-9"`` or ``"Asia/Seoul"``.
        """
        os.environ["TZ"] = tz
        time.tzset()

    def notify_settings_changed(self) -> None:
        """Call ``onSettingsChanged`` on every monitor, as Kodi does after settings are saved."""
        for monitor in self.monitors:
            monitor.onSettingsChanged()

    def raise_abort(self) -> None:
        """Send Kodi's abort signal the way Kodi 21.3 was seen to: to the monitors alive now.

        Opt-in, unlike :attr:`abort_requested`, which every monitor reads whenever it was
        created. A monitor created after this call never sees the signal: its ``waitForAbort``
        keeps returning false and its ``abortRequested`` stays false (Tier 2, 2026-11-27).
        """
        for monitor in self.monitors:
            monitor.fake_abort_signalled = True


def translate_path(path: str) -> str:
    """Turn a ``special://`` path into a local path; return other paths unchanged.

    Args:
        path: Any path.

    Returns:
        The local path.

    Raises:
        NotImplementedError: For a ``special://`` root the fake does not model.
    """
    if not path.startswith("special://"):
        return path
    name, sep, rest = path[len("special://") :].partition("/")
    if name not in state.special:
        raise NotImplementedError(f"fake Kodi has no special://{name}")
    return str(state.special[name]) + sep + rest


def _is_at_or_under(root: str, path: str) -> bool:
    """Tell whether ``path`` is ``root`` or inside it, comparing whole segments.

    Args:
        root: A folder path.
        path: Any path.

    Returns:
        Whether ``path`` is at or under ``root``.
    """
    root = strip_credentials(root).rstrip("/")
    path = strip_credentials(path)
    return path.rstrip("/") == root or path.startswith(root + "/")


def _resolve_smb(path: str) -> Path:
    """Map an ``smb://`` path to the local file behind it, applying the access rules.

    Args:
        path: An ``smb://`` path.

    Returns:
        The local path.

    Raises:
        Unreachable: If the share is unknown, or neither credentials nor a stored password open it.
    """
    match = _SMB_URL.match(path)
    if match is None:
        raise Unreachable(f"not a share path: {path}")
    host = match.group("host").lower()
    if match.group("credentials") is None and host not in state.password_servers:
        raise Unreachable(f"no credentials for {host}")
    local = state.smb_shares.get((host, match.group("share")))
    if local is None:
        raise Unreachable(f"no such share: {path}")
    rest = (match.group("rest") or "").strip("/")
    return local / rest if rest else local


def _resolve_nfs(path: str) -> Path:
    """Map an ``nfs://`` path to the local file behind it.

    Args:
        path: An ``nfs://`` path.

    Returns:
        The local path.

    Raises:
        Unreachable: If the export is unknown.
    """
    match = _NFS_URL.match(path)
    if match is None:
        raise Unreachable(f"not an export path: {path}")
    local = state.nfs_exports.get((match.group("host").lower(), match.group("export")))
    if local is None:
        raise Unreachable(f"no such export: {path}")
    rest = (match.group("rest") or "").strip("/")
    return local / rest if rest else local


def resolve(path: str) -> Path:
    """Find the local file or folder Kodi would open for a path.

    Args:
        path: A local, ``special://``, ``smb://`` or ``nfs://`` path.

    Returns:
        The local path.

    Raises:
        Unreachable: If the path is under a disconnected Source or fails the SMB access rules.
        NotImplementedError: For a scheme the fake does not model.
    """
    path = translate_path(path)
    if any(_is_at_or_under(root, path) for root in state.disconnected):
        raise Unreachable(f"disconnected: {path}")
    if path.lower().startswith("smb://"):
        return _resolve_smb(path)
    if path.lower().startswith("nfs://"):
        return _resolve_nfs(path)
    if "://" in path:
        raise NotImplementedError(f"fake Kodi cannot open {path}")
    return Path(path)


def _matching_form(path: str) -> str:
    """Write a path as ``CUtil::GetMatchingSource`` compares it, before its case folding.

    Args:
        path: A Source path or a requested folder.

    Returns:
        The path without user details, ASCII letters in lower case, with a trailing ``/``.
    """
    path = strip_credentials(path).translate(_ASCII_LOWER)
    return path if path.endswith("/") else path + "/"


def _sources_xml() -> ET.Element | None:
    """Read the ``sources.xml`` Kodi loaded: the profile's, else the master profile's.

    Returns:
        Its root element; ``None`` without a file.
    """
    for name in ("profile", "masterprofile"):
        file = state.special[name] / "sources.xml"
        if file.exists():
            return ET.parse(file).getroot()
    return None


def _is_shared(source: ET.Element) -> bool:
    """Read ``<allowsharing>`` as ``XMLUtils::GetBoolean`` does; a missing or empty one is true.

    Args:
        source: A ``<source>`` element.

    Returns:
        ``m_allowSharing``.
    """
    text = source.findtext("allowsharing")
    return not text or text.lower() not in _FALSE_WORDS


def _picture_sources() -> list[_KodiSource]:
    """Load the picture Sources as ``CMediaSourceSettings::GetSource`` does.

    A Source without a name or a path is skipped; every path gets a trailing ``/``.

    Returns:
        The Sources, in file order, with their lock state in this session.
    """
    root = _sources_xml()
    pictures = None if root is None else root.find("pictures")
    found: list[_KodiSource] = []
    for source in [] if pictures is None else list(pictures):
        name = source.findtext("name") or ""
        written = [path.text for path in source.findall("path") if path.text]
        if source.tag not in ("source", "bookmark") or not name or not written:
            continue
        locked = source.find("lockmode") is not None and name not in state.unlocked_sources
        paths = tuple(path if path.endswith("/") else path + "/" for path in written)
        found.append(_KodiSource(name, paths, locked, _is_shared(source)))
    return found


def _kodi_encode(text: str) -> str:
    """Percent-encode text as ``CURL::Encode`` does: lower-case hex of each UTF-8 byte.

    Args:
        text: Any text.

    Returns:
        The text with every byte but ASCII letters, digits and ``-._!()`` encoded.
    """
    return "".join(
        chr(byte)
        if chr(byte).isascii() and (chr(byte).isalnum() or chr(byte) in _URL_SAFE)
        else f"%{byte:02x}"
        for byte in text.encode("utf-8")
    )


def unlocked_picture_sources() -> list[dict[str, str]]:
    """Answer ``Files.GetSources`` for pictures as ``CFileOperations::GetRootDirectory`` does.

    Locked Sources are left out. A Source with several paths is one ``multipath://`` of the
    encoded paths (``CMultiPathDirectory::ConstructMultiPath``); a single SMB path loses its user
    details (``CURL::GetWithoutUserDetails``), a multipath keeps them.

    Returns:
        ``{"file": ..., "label": ...}`` per Source, in file order.
    """
    listed: list[dict[str, str]] = []
    for source in _picture_sources():
        if source.locked:
            continue
        if len(source.paths) > 1:
            file = "multipath://" + "".join(_kodi_encode(path) + "/" for path in source.paths)
        else:
            file = source.paths[0]
            if file.lower().startswith("smb://"):
                file = strip_credentials(file)
        listed.append({"file": file, "label": source.name})
    return listed


def remote_access_allowed(path: str) -> bool:
    """Tell whether JSON-RPC may open a path, as ``CFileUtils::RemoteAccessAllowed`` does.

    The picture Source with the longest path containing it decides (``CUtil::GetMatchingSource``):
    it must be unlocked and shared. Kodi compares with ``StringUtils::StartsWithNoCase``, which
    folds only ASCII letters, and keeps the first of equally long matches. Only picture Sources
    are modelled; Kodi also accepts an unlocked, shared Source of another media type, and refuses
    a path in no Source, which the fake lets through so that tests may list any folder.

    Args:
        path: The requested folder.

    Returns:
        Whether Kodi answers instead of ``Invalid params.``.
    """
    local = _matching_form(translate_path(path))
    best: tuple[int, _KodiSource] | None = None
    for source in _picture_sources():
        for part in source.paths:
            root = _matching_form(translate_path(part))
            if local.startswith(root) and (best is None or len(root) > best[0]):
                best = (len(root), source)
    return best is None or (not best[1].locked and best[1].shared)


def press(action_id: int, button_code: int = 0) -> WindowEvent:
    """Make a window event: the user triggers an action (``onAction``).

    Args:
        action_id: One of the ``xbmcgui.ACTION_*`` constants.
        button_code: The code of the key a keymap mapped to the action, which Kodi's action
            carries (``CAction(actionID, name, key)``, Action.cpp), such as ``0xF008`` for the
            keyboard's Backspace mapped to Back; 0 for none.

    Returns:
        The event, for :meth:`State.script_window`.
    """

    def event(window: xbmcgui.WindowXMLDialog) -> None:
        """Deliver the action to the window.

        Args:
            window: The open window.
        """
        import xbmcgui

        action = xbmcgui.Action()
        action._id = action_id  # Kodi builds actions from a CAction, a constructor Python lacks.
        action._button_code = button_code
        window.onAction(action)

    return event


def key(button_code: int) -> WindowEvent:
    """Make a window event: the user presses a key that no keymap maps for the window.

    Kodi then delivers ``ACTION_NONE`` (0) with the key's button code (``CInputManager::HandleKey``
    looks the key up in the window's keymap section, then ``global``; research R14 addendum).

    Args:
        button_code: The key's button code, such as ``0xF087`` for Delete.

    Returns:
        The event, for :meth:`State.script_window`.
    """

    def event(window: xbmcgui.WindowXMLDialog) -> None:
        """Deliver the action to the window.

        Args:
            window: The open window.
        """
        import xbmcgui

        action = xbmcgui.Action()
        action._id = 0  # ACTION_NONE
        action._button_code = button_code
        window.onAction(action)

    return event


def press_ok() -> WindowEvent:
    """Make a window event: the user presses OK on a keyboard or remote (T179).

    The focused control gets it as a click (``onClick``), then ``onAction`` gets
    ``ACTION_SELECT_ITEM``; with no control focused, Kodi only focuses the window's default
    control (:attr:`State.window_default_controls`) and ``onAction`` still runs. Unlike
    :func:`click`, a mouse click, it focuses nothing first.

    Returns:
        The event, for :meth:`State.script_window`.
    """

    def event(window: xbmcgui.WindowXMLDialog) -> None:
        """Deliver OK to the window.

        Args:
            window: The open window.
        """
        window._ok_key()

    return event


def click(control_id: int) -> WindowEvent:
    """Make a window event: the user focuses a control and clicks it (``onClick``).

    Args:
        control_id: The control ID.

    Returns:
        The event, for :meth:`State.script_window`.
    """

    def event(window: xbmcgui.WindowXMLDialog) -> None:
        """Focus the control and deliver the click.

        Args:
            window: The open window.
        """
        window.setFocusId(control_id)
        window.onClick(control_id)

    return event


def list_dir(path: str) -> list[Path]:
    """List a folder the way Kodi's directory loader does: hidden (dot) entries are skipped.

    Args:
        path: A folder path Kodi would open.

    Returns:
        The visible entries, sorted by name.

    Raises:
        Unreachable: If the folder cannot be opened or listed.
    """
    try:
        entries = list(resolve(path).iterdir())
    except Unreachable:
        raise
    except OSError as error:
        raise Unreachable(str(error)) from error
    return sorted((e for e in entries if not e.name.startswith(".")), key=lambda e: e.name)


def reset(root: Path) -> None:
    """Start a fresh Kodi: new state, the real clock, and the original timezone.

    Args:
        root: An empty directory for the new Kodi's special folders.
    """
    global state
    time.time = _REAL_TIME
    if _ORIGINAL_TZ is None:
        os.environ.pop("TZ", None)
    else:
        os.environ["TZ"] = _ORIGINAL_TZ
    time.tzset()
    state = State(root)


state: State
