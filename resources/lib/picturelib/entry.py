"""Hand-over point for the addon's four Kodi entry-point stubs (tasks T043).

``default.py`` serves both the plugin source and the script, told apart by ``sys.argv``:

- Plugin: ``[plugin URL, handle, "?query"]``. The URL and query go to ``lookup.router``.
- Script (``RunScript(script.picturelib,action=<name>,...)``): ``[script path, "key=value", ...]``.
  ``action`` picks a function from :data:`ACTIONS`; each user story adds its actions there.
  Without arguments (Add-ons > Picture add-ons) the ``settings`` action opens the settings dialog
  on its first category, as the plugin root does; the album list is ``action=albums`` (US3).
  ``action=update`` runs the startup library update whatever its setting says, for an external
  scheduler such as cron through ``kodi-send`` (T254). Its ``confirm=true`` or ``confirm=false``
  (any letter case) overrides "Confirm before deleting" for that run; another value is logged as a
  warning and the setting decides (T256). An action not in the table yet shows "Coming soon.".

Before either, the library is opened once, so it is created or migrated (research R16) before any
handler runs. If it cannot be opened, one notice says why and what to do (FR-052); the plugin
listing then ends with ``succeeded=False`` (external-lookup §3).
"""

from __future__ import annotations

import sys
from typing import Callable, Mapping, Sequence

from .kodi import log, monitor, plugin, session, settings, ui
from .library import autoupdate, clean, first_run
from .lookup import router
from .slideshow import launch
from .storage import backup, db
from .ui import album_list, context_library, exclusions, transfer

Action = Callable[[Mapping[str, str]], object]

# Script actions by name. A handler gets every ``key=value`` argument, ``action`` included; what
# it returns is ignored.
ACTIONS: dict[str, Action] = {
    "settings": lambda params: settings.open_dialog(),
    "albums": lambda params: album_list.run(),
    "manage_exclusions": lambda params: exclusions.run(),
    "clean": lambda params: clean.clean_library(),
    "export": lambda params: transfer.run_export(),
    "import": lambda params: transfer.run_import(),
    "update": lambda params: autoupdate.update(_confirm_override(params)),
}
DEFAULT_ACTION = "settings"

_CONFIRM_WORDS = {"true": True, "false": False}  # the update's ``confirm``, lower-cased
_COMING_SOON = 30007
# Why the library could not be opened, and the notice for it.
_OPEN_ERRORS: tuple[tuple[type[Exception], int], ...] = (
    (db.DowngradeError, 30009),
    (db.UnsupportedSqliteError, 30010),
    (db.DatabaseBusyError, 30011),
    (backup.BackupError, 30012),
    (db.DamagedLibraryError, 30013),
)
_OPEN_ERROR_TYPES = tuple(error_type for error_type, _ in _OPEN_ERRORS)
# The home-window property the "add the recursive slideshow menu" setting is copied to.
_MENU_SETTINGS: tuple[tuple[str, Callable[[], bool]], ...] = (
    (session.MENU_SLIDESHOW, settings.menu_slideshow),
)


def run_default() -> None:
    """Run the script and plugin entry point, ``default.py``."""
    is_plugin = sys.argv[0].startswith("plugin://")
    try:
        db.open_library().close()
        if is_plugin:
            router.route(sys.argv[0] + sys.argv[2])
        else:
            _run_action(sys.argv[1:])
    except _OPEN_ERROR_TYPES as error:
        _report_unopenable(error)
        if is_plugin:
            plugin.end(False)


def _run_action(args: Sequence[str]) -> None:
    """Run the script action the arguments name.

    Args:
        args: The script arguments, each ``key=value``.
    """
    params = dict(arg.partition("=")[::2] for arg in args)
    action = ACTIONS.get(params.get("action", DEFAULT_ACTION))
    if action is None:
        ui.notify(_COMING_SOON)
        return
    action(params)


def _confirm_override(params: Mapping[str, str]) -> bool | None:
    """Read the update's ``confirm`` argument, which overrides "Confirm before deleting".

    A value that is neither ``true`` nor ``false`` (letter case ignored) is logged as a warning,
    so a scheduler's typo can be found, and left to the setting.

    Args:
        params: The script arguments.

    Returns:
        Whether to ask before deleting; ``None`` to follow the setting.
    """
    if "confirm" not in params:
        return None
    value = params["confirm"]
    confirm = _CONFIRM_WORDS.get(value.lower())
    if confirm is None:
        log.warning(f"update: ignoring confirm={value!r}, not true or false; the setting decides")
    return confirm


def _report_unopenable(error: Exception) -> None:
    """Log why the library could not be opened and show its notice.

    Args:
        error: One of the errors of :data:`_OPEN_ERRORS`.
    """
    log.error(f"cannot open the library: {type(error).__name__}: {error}")
    ui.notify(next(notice for kind, notice in _OPEN_ERRORS if isinstance(error, kind)))


def run_service() -> None:
    """Run the service entry point, ``service.py``: make the session ID, then wait for shutdown.

    The monitor is created first, so Kodi's abort signal reaches it also while the update runs.
    The menu setting is copied to its home-window property first and again each time the user
    saves the settings (research R11). In between, the question to build a missing library
    (T253) and then the automatic update, if it is on (PRD §7.4.3), run.
    """
    monitor.start(_publish_menu_settings)
    session.session_id()
    _publish_menu_settings()
    _run_step(first_run.run, "first run")
    _run_step(autoupdate.run, "automatic update")
    monitor.wait_for_abort()


def _run_step(step: Callable[[], object], name: str) -> None:
    """Run a library step of the service start; no error of it may keep the service from waiting.

    A library that cannot be opened gets its notice, as at the other entry points. Any other
    error is logged (credentials hidden) and dropped: the menu property must keep following the
    settings.

    Args:
        step: The step.
        name: What the log calls the step, such as ``"automatic update"``.
    """
    try:
        step()
    except _OPEN_ERROR_TYPES as error:
        _report_unopenable(error)
    except Exception as error:  # the service must reach its wait whatever the step raised
        log.error(f"{name} failed: {type(error).__name__}: {error}")


def _publish_menu_settings() -> None:
    """Copy the menu setting to the home-window property ``addon.xml`` reads.

    A setting Kodi cannot read (``TypeError``) is logged and its property left as it was, so the
    service keeps running.
    """
    for key, read in _MENU_SETTINGS:
        try:
            shown = read()
        except TypeError as error:
            log.warning(f"cannot read the menu setting for {key}: {error}")
            continue
        session.set_home_property(key, "true" if shown else "false")


def run_context_library() -> None:
    """Run the "PictureLib..." context menu entry point, ``context_library.py`` (tasks T062).

    The library is opened first, as for ``default.py``; if it cannot be, its notice shows instead
    of the menu.
    """
    try:
        db.open_library().close()
        context_library.run()
    except _OPEN_ERROR_TYPES as error:
        _report_unopenable(error)


def run_context_slideshow() -> None:
    """Run the recursive slideshow context menu, ``context_slideshow.py`` (tasks T108).

    The library is opened first, as for ``default.py``; if it cannot be, its notice shows and no
    slideshow starts.
    """
    try:
        db.open_library().close()
        launch.run()
    except _OPEN_ERROR_TYPES as error:
        _report_unopenable(error)
