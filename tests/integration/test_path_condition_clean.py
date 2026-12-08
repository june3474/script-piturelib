"""Clean vanished smart-album path conditions (T262, PRD §7.4.1)."""

from __future__ import annotations

import shutil
import sqlite3
import sys
from typing import Callable, Mapping

import fakekodi
import pytest
from fakekodi import Source, SourceEntry
from picturelib import entry
from picturelib.domain.smart import Category, Condition
from picturelib.kodi import session, ui, vfs
from picturelib.library import albums as library_albums
from picturelib.library import autoupdate, clean, deletion, remove, sources
from picturelib.library.scan import scan
from picturelib.storage import smart
from picturelib.transfer import importer

from integration.library_builder import smart_album, smart_query, user_album

# Registers "delete empty albums" with deletion, as every entry point's imports do.
import picturelib.library.albums  # noqa: F401  # isort: skip

CONFIRM = "Clean the library? The original files are not changed.[CR]"

SourceBuilder = Callable[..., Source]


def _album_id(conn: sqlite3.Connection, public_id: str) -> int:
    """Give a user album's internal ID.

    Args:
        conn: A library connection.
        public_id: The album's public ID.

    Returns:
        The album's internal ID.
    """
    row = conn.execute("SELECT id FROM album WHERE public_id = ?", (public_id,)).fetchone()
    assert row is not None
    return int(row[0])


def _questions(kodi: fakekodi.State) -> list[str]:
    """List the yes/no question texts shown so far.

    Args:
        kodi: The fake Kodi state.

    Returns:
        The question texts, in order.
    """
    return [str(call.args["message"]) for call in kodi.dialog_calls if call.method == "yesno"]


def _path_values(conn: sqlite3.Connection, public_id: str) -> list[str]:
    """List one smart album's remaining path-condition values.

    Args:
        conn: A library connection.
        public_id: The album's public ID.

    Returns:
        Values in definition order.
    """
    query = smart.load_smart(conn, _album_id(conn, public_id))
    assert query is not None
    return [str(condition.value) for condition in query.categories[5].conditions]


def _notifications(kodi: fakekodi.State) -> list[str]:
    """List notification messages shown so far.

    Args:
        kodi: The fake Kodi state.

    Returns:
        Messages in display order.
    """
    return [
        str(call.args["message"]) for call in kodi.dialog_calls if call.method == "notification"
    ]


def test_clean_asks_and_drops_an_outside_path_when_no_records_are_deleted(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
) -> None:
    """Breaks if an outside-Source path is ignored or zero records skip confirmation.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    make_source({}, name="photos")
    public_id = smart_album(
        library_db,
        "여행 경로",
        smart_query({"path": [Condition("items", "under", "/gone/폴더")]}),
    )
    kodi.script_dialog("yesno", True)

    deleted = clean.clean_library()

    query = smart.load_smart(library_db, _album_id(library_db, public_id))
    assert query is not None
    assert deleted == 0
    assert query.is_empty_definition()
    assert _questions(kodi) == [
        CONFIRM + "To remove: 0 records"
        "[CR]Smart albums losing a path condition (folder gone): 여행 경로"
    ]


def test_clean_drops_a_path_when_its_source_was_removed_even_if_the_folder_exists(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """Breaks if a removed Source's still-accessible folder is queried instead of dropped.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    source = make_source({"kept/a.jpg": b"a"}, name="removed")
    value = f"{source.local_dir}/kept"
    public_id = smart_album(
        library_db,
        "Removed Source",
        smart_query({"path": [Condition("items", "under", value)]}),
    )
    kodi.write_sources()
    kodi.script_dialog("yesno", True)

    clean.clean_library()

    assert _path_values(library_db, public_id) == []
    assert (source.local_dir / "kept").is_dir()


def test_clean_drops_a_deleted_folder_below_a_reachable_nonempty_source(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
) -> None:
    """Breaks if clean never asks directory existence inside a listed Source.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    source = make_source({"gone/a.jpg": b"a", "kept.jpg": b"k"}, name="photos")
    public_id = smart_album(
        library_db,
        "Deleted folder",
        smart_query({"path": [Condition("items", "in", f"{source.local_dir}/gone")]}),
    )
    before = smart.load_smart(library_db, _album_id(library_db, public_id))
    assert before is not None
    assert not before.is_empty_definition()
    assert sources.load_sources().roots[0].identity_root == str(source.local_dir)
    shutil.rmtree(source.local_dir / "gone")
    with ui.progress() as shown:
        plan = clean.plan_clean(library_db, shown)
    assert plan is not None
    assert plan.vanished_paths == [f"{source.local_dir}/gone"]
    kodi.script_dialog("yesno", True)

    clean.clean_library()

    query = smart.load_smart(library_db, _album_id(library_db, public_id))
    assert query is not None
    assert query.is_empty_definition()


@pytest.mark.parametrize("operator", ["under", "in"])
def test_clean_keeps_an_existing_folder_even_when_the_folder_is_empty(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    operator: str,
) -> None:
    """Breaks if an empty existing directory is confused with a vanished directory.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        operator: Each path operator follows the same disappearance rule.
    """
    source = make_source({"kept.jpg": b"k"}, name="photos")
    (source.local_dir / "빈 폴더").mkdir()
    value = f"{source.local_dir}/빈 폴더"
    public_id = smart_album(
        library_db,
        f"Empty {operator}",
        smart_query({"path": [Condition("items", operator, value)]}),
    )

    assert clean.clean_library() == 0
    assert _path_values(library_db, public_id) == [value]
    assert _questions(kodi) == []


def test_clean_keeps_a_path_equal_to_a_listed_source_root(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """Breaks if the Source root itself is sent to a needless or malformed existence check.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    source = make_source({"kept.jpg": b"k"}, name="photos")
    value = str(source.local_dir)
    public_id = smart_album(
        library_db,
        "Source root",
        smart_query({"path": [Condition("items", "under", value)]}),
    )

    clean.clean_library()

    assert _path_values(library_db, public_id) == [value]
    assert _questions(kodi) == []


def test_clean_keeps_a_missing_folder_while_its_source_is_unreachable(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """Breaks if an UNOPENED root is judged as proof that its folder vanished.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    source = make_source({"gone/a.jpg": b"a"}, kind="smb", name="photos")
    value = "smb://nas/photos/gone"
    public_id = smart_album(
        library_db,
        "Offline",
        smart_query({"path": [Condition("items", "under", value)]}),
    )
    shutil.rmtree(source.local_dir / "gone")
    kodi.disconnect(source.path)

    clean.clean_library()

    assert _path_values(library_db, public_id) == [value]
    assert _questions(kodi) == []


def test_clean_keeps_a_missing_folder_while_its_source_root_is_empty(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """Breaks if an EMPTY mount is judged despite the mount-protection rule.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    source = make_source({"gone/a.jpg": b"a"}, name="usb")
    value = f"{source.local_dir}/gone"
    public_id = smart_album(
        library_db,
        "Empty mount",
        smart_query({"path": [Condition("items", "under", value)]}),
    )
    shutil.rmtree(source.local_dir / "gone")

    clean.clean_library()

    assert _path_values(library_db, public_id) == [value]
    assert _questions(kodi) == []


def test_clean_keeps_a_missing_folder_inside_a_restricted_source(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """Breaks if a restricted root is judged through xbmcvfs, which bypasses Kodi's lock.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    source = make_source({"gone/a.jpg": b"a", "kept.jpg": b"k"}, name="private")
    value = f"{source.local_dir}/gone"
    public_id = smart_album(
        library_db,
        "Restricted",
        smart_query({"path": [Condition("items", "under", value)]}),
    )
    shutil.rmtree(source.local_dir / "gone")
    kodi.write_sources(SourceEntry("private", (source.path,), allowsharing="false"))

    clean.clean_library()

    assert _path_values(library_db, public_id) == [value]
    assert _questions(kodi) == []


def test_clean_keeps_a_path_when_an_equally_deep_source_definition_is_restricted(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """Breaks if a listed tied root wins over another equally deep restricted definition.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    source = make_source({"gone/a.jpg": b"a", "kept.jpg": b"k"}, name="shared")
    value = f"{source.local_dir}/gone"
    public_id = smart_album(
        library_db,
        "Tied restriction",
        smart_query({"path": [Condition("items", "under", value)]}),
    )
    shutil.rmtree(source.local_dir / "gone")
    kodi.write_sources(
        SourceEntry("open", (source.path,)),
        SourceEntry("restricted", (source.path,), allowsharing="false"),
    )

    clean.clean_library()

    assert _path_values(library_db, public_id) == [value]
    assert _questions(kodi) == []


def test_clean_matches_a_source_root_with_ascii_case_ignored(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """Breaks if a case-different root is treated as outside all Sources without an exists call.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    source = make_source({"gone/a.jpg": b"a", "kept.jpg": b"k"}, name="Photos")
    root = str(source.local_dir)
    value = root.upper() + "/gone"
    public_id = smart_album(
        library_db,
        "Case",
        smart_query({"path": [Condition("items", "under", value)]}),
    )
    shutil.rmtree(source.local_dir / "gone")
    kodi.script_dialog("yesno", True)

    clean.clean_library()

    assert _path_values(library_db, public_id) == []


def test_case_different_source_root_does_not_make_an_existing_folder_outside(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """Breaks if ASCII case folding is skipped and a valid path is called outside all Sources.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    source = make_source({"kept/a.jpg": b"a", "root.jpg": b"k"}, name="Photos")
    value = str(source.local_dir).upper() + "/kept"
    public_id = smart_album(
        library_db,
        "Case existing",
        smart_query({"path": [Condition("items", "under", value)]}),
    )

    clean.clean_library()

    assert _path_values(library_db, public_id) == [value]
    assert _questions(kodi) == []


def test_clean_uses_the_deepest_nested_source_for_folder_access(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """Breaks if a nested folder is judged through the outer root instead of the inner Source.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    outer = make_source({"inner/gone/a.jpg": b"a", "inner/kept.jpg": b"k"}, name="outer")
    inner = f"{outer.path}inner/"
    kodi.write_sources(SourceEntry("outer", (outer.path,)), SourceEntry("inner", (inner,)))
    value = f"{outer.local_dir}/inner/gone"
    public_id = smart_album(
        library_db,
        "Nested",
        smart_query({"path": [Condition("items", "under", value)]}),
    )
    shutil.rmtree(outer.local_dir / "inner" / "gone")
    kodi.script_dialog("yesno", True)

    clean.clean_library()

    assert _path_values(library_db, public_id) == []


def test_automatic_update_without_confirmation_applies_condition_only_changes(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """Breaks if auto-update treats a condition-only plan as nothing or returns the wrong count.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    make_source({}, name="photos")
    public_id = smart_album(
        library_db,
        "Auto gone",
        smart_query({"path": [Condition("items", "under", "/outside/auto")]}),
    )
    kodi.settings["autoupdate"] = True
    kodi.settings["autoupdate_confirm_delete"] = False
    before = session.library_version()

    deleted = autoupdate.run()

    after = session.library_version()
    assert deleted == 0
    assert _path_values(library_db, public_id) == []
    assert _questions(kodi) == []
    assert after != before


def test_condition_only_clean_runs_the_empty_album_cascade(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """Breaks if post-delete hooks still run only when at least one record was deleted.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    make_source({}, name="photos")
    child_public = smart_album(
        library_db,
        "Vanished smart",
        smart_query({"path": [Condition("items", "under", "/outside/child")]}),
    )
    parent_public = user_album(library_db, "Parent")
    child_id = _album_id(library_db, child_public)
    parent_id = _album_id(library_db, parent_public)
    library_db.execute(
        "INSERT INTO album_member (album_id, position, member_album_id) VALUES (?, 1, ?)",
        (parent_id, child_id),
    )
    library_db.commit()
    kodi.settings["delete_empty_albums"] = True
    kodi.script_dialog("yesno", True)

    clean.clean_library()

    names = library_db.execute(
        "SELECT name FROM album WHERE type <> 'system' ORDER BY name_key"
    ).fetchall()
    assert names == []
    assert _questions(kodi) == [
        CONFIRM + "To remove: 0 records"
        "[CR]Albums to be deleted: Parent, Vanished smart"
        "[CR]Smart albums losing a path condition (folder gone): Vanished smart"
    ]


def test_dropping_a_path_condition_tidies_unmatched_category_brackets(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """Breaks if `A AND (B OR path)` keeps B's unmatched opening parenthesis after the drop.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    make_source({}, name="photos")
    base = smart_query({})
    categories = list(base.categories)
    categories[1] = Category("date", "and", 0, 0, (Condition("rep_date", "after", "2024-01-01"),))
    categories[2] = Category(
        "place", "and", 1, 0, (Condition("country", "eq", "Korea, Republic of"),)
    )
    categories[5] = Category("path", "or", 0, 1, (Condition("items", "under", "/outside/bracket"),))
    query = base._replace(categories=tuple(categories))
    assert query.validate() == []
    public_id = smart_album(library_db, "Bracket", query)
    kodi.script_dialog("yesno", True)

    clean.clean_library()

    remaining = smart.load_smart(library_db, _album_id(library_db, public_id))
    assert remaining is not None
    assert remaining.categories[1].conditions == (Condition("rep_date", "after", "2024-01-01"),)
    assert remaining.categories[2].conditions == (Condition("country", "eq", "Korea, Republic of"),)
    assert (remaining.categories[2].open, remaining.categories[5].close) == (0, 0)


def test_two_albums_sharing_a_folder_both_lose_it_after_one_existence_check(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Breaks if checks are per row, or deleting one matching row leaves another album unchanged.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        monkeypatch: Replaces only the VFS boundary to count the target directory query.
    """
    source = make_source({"gone/a.jpg": b"a", "kept.jpg": b"k"}, name="photos")
    value = f"{source.local_dir}/gone"
    first = smart_album(
        library_db,
        "zeta",
        smart_query({"path": [Condition("items", "under", value)]}),
    )
    second = smart_album(
        library_db,
        "Alpha",
        smart_query({"path": [Condition("items", "under", value)]}),
    )
    shutil.rmtree(source.local_dir / "gone")
    real_exists = vfs.exists
    checked: list[str] = []

    def recording(path: str) -> bool:
        """Record directory existence queries and delegate to the fake VFS.

        Args:
            path: The access path queried.

        Returns:
            The fake VFS result.
        """
        if path.endswith("/gone/"):
            checked.append(path)
        return real_exists(path)

    monkeypatch.setattr(vfs, "exists", recording)
    kodi.script_dialog("yesno", True)

    clean.clean_library()

    assert (_path_values(library_db, first), _path_values(library_db, second)) == ([], [])
    assert checked == [f"{source.local_dir}/gone/"]
    assert _questions(kodi) == [
        CONFIRM + "To remove: 0 records"
        "[CR]Smart albums losing a path condition (folder gone): Alpha, zeta"
    ]


def test_declining_a_condition_only_clean_changes_nothing_and_does_not_bump_version(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """Breaks if dry-run changes escape rollback or a declined summary still applies the drop.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    make_source({}, name="photos")
    value = "/outside/declined"
    public_id = smart_album(
        library_db,
        "Declined",
        smart_query({"path": [Condition("items", "under", value)]}),
    )
    before = session.library_version()
    kodi.script_dialog("yesno", False)

    assert clean.clean_library() == 0
    assert _path_values(library_db, public_id) == [value]
    assert session.library_version() == before


def test_failure_after_condition_drop_rolls_back_the_drop_and_job_status(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Breaks if drops occur outside the records, hooks, and job-status transaction.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        monkeypatch: Adds a hook that passes the dry run and fails the real apply.
    """
    make_source({}, name="photos")
    value = "/outside/rollback"
    public_id = smart_album(
        library_db,
        "Rollback",
        smart_query({"path": [Condition("items", "under", value)]}),
    )
    monkeypatch.setattr(deletion, "_POST_DELETE", list(deletion._POST_DELETE))
    calls: list[int] = []

    def failing(conn: sqlite3.Connection, removed: Mapping[int, int]) -> list[deletion.Album]:
        """Fail during the real apply, after allowing the dry run.

        Args:
            conn: The transaction's connection.
            removed: Removed picture-member counts by album.

        Returns:
            No deleted albums during the dry run.

        Raises:
            sqlite3.OperationalError: During the second (real) invocation.
        """
        calls.append(1)
        if len(calls) == 2:
            raise sqlite3.OperationalError("database or disk is full")
        return []

    deletion.register_post_delete(failing)
    kodi.script_dialog("yesno", True)

    assert clean.clean_library() is None
    assert _path_values(library_db, public_id) == [value]
    assert library_db.execute(
        "SELECT status FROM write_job WHERE kind = 'clean' ORDER BY id DESC LIMIT 1"
    ).fetchone() == ("failed",)


def test_manual_condition_only_clean_has_a_sensible_notice_and_credential_free_log(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """Breaks if the result says only zero records or logs the Source's credentials.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    source = make_source(
        {"gone/a.jpg": b"a", "kept.jpg": b"k"}, kind="smb", credentials="inline", name="nas"
    )
    value = "smb://nas/nas/gone"
    smart_album(
        library_db,
        "Credential safe",
        smart_query({"path": [Condition("items", "under", value)]}),
    )
    shutil.rmtree(source.local_dir / "gone")
    kodi.script_dialog("yesno", True)
    before = session.library_version()

    assert clean.clean_library() == 0
    assert _notifications(kodi)[-1] == "Library cleaned: removed 1 vanished path conditions"
    assert session.library_version() != before
    assert any("Credential safe" in text and value in text for text, _level in kodi.log)
    assert all("user:pw" not in text for text, _level in kodi.log)


def test_automatic_update_with_confirmation_declined_keeps_the_condition(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """Breaks if auto-update applies a condition-only change before or despite confirmation.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    make_source({}, name="photos")
    value = "/outside/auto-decline"
    public_id = smart_album(
        library_db,
        "Auto decline",
        smart_query({"path": [Condition("items", "under", value)]}),
    )
    kodi.settings["autoupdate"] = True
    kodi.settings["autoupdate_confirm_delete"] = True
    kodi.script_dialog("yesno", False)

    assert autoupdate.run() == 0
    assert _path_values(library_db, public_id) == [value]
    assert len(_questions(kodi)) == 1


@pytest.mark.parametrize(
    ("argument", "answer", "remaining", "question_count"),
    [
        pytest.param("confirm=false", None, [], 0, id="false-applies-without-question"),
        pytest.param("confirm=true", False, ["/outside/action"], 1, id="true-decline-keeps"),
    ],
)
def test_update_action_confirmation_override_controls_condition_drops(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    monkeypatch: pytest.MonkeyPatch,
    argument: str,
    answer: bool | None,
    remaining: list[str],
    question_count: int,
) -> None:
    """Breaks if action=update ignores confirm=true/false for condition-only plans.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        monkeypatch: Supplies the script action's argv.
        argument: The confirmation override.
        answer: The scripted response, or none when no question is allowed.
        remaining: Expected stored path values after the action.
        question_count: Expected number of confirmation questions.
    """
    make_source({}, name="photos")
    public_id = smart_album(
        library_db,
        f"Action {argument}",
        smart_query({"path": [Condition("items", "under", "/outside/action")]}),
    )
    monkeypatch.setattr(
        sys, "argv", ["/kodi/addons/script.picturelib/default.py", "action=update", argument]
    )
    if answer is not None:
        kodi.script_dialog("yesno", answer)

    entry.run_default()

    assert _path_values(library_db, public_id) == remaining
    assert len(_questions(kodi)) == question_count


def test_other_library_flows_never_judge_a_vanished_path_condition(
    library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """Breaks if scan, list, remove, save, or import preview gains clean's destructive judgment.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
    """
    source = make_source({}, name="photos")
    value = "/outside/not-clean"
    query = smart_query({"path": [Condition("items", "under", value)]})
    public_id = smart_album(library_db, "Not clean", query)

    scan([source.path])
    assert _path_values(library_db, public_id) == [value]
    assert library_albums.album_list(library_db, [str(source.local_dir)])
    assert _path_values(library_db, public_id) == [value]
    assert remove.remove_paths([]) == 0
    assert _path_values(library_db, public_id) == [value]
    library_albums.save_smart(library_db, public_id, "Not clean", None, query)
    assert _path_values(library_db, public_id) == [value]
    plan = importer.ImportPlan((), (), 0, (str(source.local_dir),), ())
    with ui.progress() as shown:
        report = importer.preview(library_db, plan, shown)

    assert report is not None
    assert _path_values(library_db, public_id) == [value]


def test_cancellation_between_distinct_path_checks_keeps_every_condition(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Breaks if path existence checks do not honor cancellation between distinct values.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        monkeypatch: Requests Kodi shutdown after the first directory existence check.
    """
    source = make_source({"kept.jpg": b"k"}, name="photos")
    first = f"{source.local_dir}/gone-1"
    second = f"{source.local_dir}/gone-2"
    public_id = smart_album(
        library_db,
        "Cancelled checks",
        smart_query(
            {
                "path": [
                    Condition("items", "under", first),
                    Condition("items", "under", second, "or"),
                ]
            }
        ),
    )
    real_exists = vfs.exists
    checked: list[str] = []

    def aborting(path: str) -> bool:
        """Request shutdown after answering the first condition directory query.

        Args:
            path: The VFS path queried.

        Returns:
            The real fake-VFS answer.
        """
        if "/gone-" in path:
            checked.append(path)
            kodi.abort_requested = True
        return real_exists(path)

    monkeypatch.setattr(vfs, "exists", aborting)

    clean.clean_library()

    assert checked == [first + "/"]
    assert _path_values(library_db, public_id) == [first, second]
    assert _questions(kodi) == []


def test_path_drop_summary_string_is_localized_in_english_and_korean() -> None:
    """Breaks if either shipped catalog lacks the exact user-facing clean-summary line."""
    language = fakekodi.REPO_ROOT / "resources" / "language"
    english = fakekodi.read_po(language / "resource.language.en_gb" / "strings.po")
    korean = (language / "resource.language.ko_kr" / "strings.po").read_text(encoding="utf-8")

    assert english[30439] == "Smart albums losing a path condition (folder gone): {albums}"
    assert (
        'msgctxt "#30439"\n'
        'msgid "Smart albums losing a path condition (folder gone): {albums}"\n'
        'msgstr "폴더가 사라져 경로 조건이 지워지는 스마트 앨범: {albums}"'
    ) in korean


def test_summary_names_an_album_once_when_two_of_its_path_conditions_vanish(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """Breaks if an album losing two path conditions is listed twice in the summary.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    make_source({}, name="photos")
    smart_album(
        library_db,
        "Twice",
        smart_query(
            {
                "path": [
                    Condition("items", "under", "/gone/a"),
                    Condition("items", "under", "/gone/b"),
                ]
            }
        ),
    )
    kodi.script_dialog("yesno", True)

    clean.clean_library()

    assert _questions(kodi) == [
        CONFIRM
        + "To remove: 0 records[CR]Smart albums losing a path condition (folder gone): Twice"
    ]


def test_dropping_a_vanished_value_keeps_a_sibling_value_it_is_a_prefix_of(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """Breaks if conditions are dropped by value prefix: ``…/ab`` vanishes, ``…/abc`` exists.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    source = make_source({"abc/x.jpg": b"x"}, name="photos")
    vanished = f"{source.local_dir}/ab"
    existing = f"{source.local_dir}/abc"
    first = smart_album(
        library_db,
        "Vanished",
        smart_query({"path": [Condition("items", "under", vanished)]}),
    )
    second = smart_album(
        library_db,
        "Existing",
        smart_query({"path": [Condition("items", "under", existing)]}),
    )
    kodi.script_dialog("yesno", True)

    clean.clean_library()

    assert _path_values(library_db, first) == []
    assert _path_values(library_db, second) == [existing]


def test_the_deepest_nested_source_decides_whether_a_missing_folder_is_judged(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """Breaks if the outer listed Source judges a folder below an inner Source with an empty root.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    source = make_source({"kept.jpg": b"k"}, name="outer")
    (source.local_dir / "emptydir").mkdir()
    value = f"{source.local_dir}/emptydir/sub"
    public_id = smart_album(
        library_db,
        "Below an empty inner root",
        smart_query({"path": [Condition("items", "under", value)]}),
    )
    kodi.write_sources(
        SourceEntry("outer", (source.path,)),
        SourceEntry("inner", (source.path + "emptydir/",)),
    )

    clean.clean_library()

    assert _path_values(library_db, public_id) == [value]
    assert _questions(kodi) == []
