"""Tests for the performance PoC tools ``tools/perf/`` (tasks T081, T083, research R19).

``make_library`` writes a synthetic photo tree into a fresh ``tmp_path``; the files are read back
with the addon's own readers (``media.exif``, ``media.mp4``), as the scan reads them. Expected
counts are hand-computed from the distribution: shares are floored (``int(share * count)``).

``measure``'s pure parts are tested here: ``kodi.log`` parsing, the statistics (median, the
nearest-rank percentile), the report rows and table, the probe summary, the scan phase, the
lookup URLs, credential masking and the arguments. Its JSON-RPC transports (HTTP and Kodi's TCP
server) are tested against local servers in ``test_perf_tcp.py``.
"""

from __future__ import annotations

import collections
import json
import os
import subprocess
import sys
import unicodedata
from pathlib import Path

import fakekodi
import pytest
from picturelib.media import exif, mp4

from tools.perf import make_library, measure
from tools.perf.make_library import Distribution

MAKE_LIBRARY = Path(__file__).resolve().parents[2] / "tools" / "perf" / "make_library.py"
MEASURE = MAKE_LIBRARY.with_name("measure.py")
MP4_2024_05_03 = 3_797_582_301  # 2024-05-03 11:58:21 UTC in seconds since 1904-01-01
SEOUL = (37.5665, 126.978)
SMALL = Distribution(
    total=20,
    depth=2,
    fanout=2,
    png_share=0.1,
    video_share=0.25,
    gps_share=0.5,
    no_exif_share=0.25,
    hangul_every=3,
    seed=7,
)
"""4 leaf folders, 6 folders; 2 PNG, 5 MP4, 13 JPEG (6 with GPS, 3 without EXIF, 4 date only)."""


class _BytesReader:
    """A ``mp4.RangeReadable`` over bytes in memory.

    Attributes:
        size: The data size.
    """

    def __init__(self, data: bytes) -> None:
        """Wrap the data.

        Args:
            data: The file bytes.
        """
        self._data = data
        self.size = len(data)

    def read_range(self, offset: int, size: int) -> bytes:
        """Read bytes at a position.

        Args:
            offset: The position.
            size: The most bytes to read.

        Returns:
            The bytes.
        """
        return self._data[offset : offset + size]


def _pictures(root: Path) -> list[Path]:
    """List the picture files of a generated tree (not the tool's marker file).

    Args:
        root: The output directory.

    Returns:
        The files with a picture extension, sorted.
    """
    found = [path for path in root.rglob("*") if path.is_file()]
    return sorted(path for path in found if path.suffix in (".jpg", ".png", ".mp4"))


def _folders(root: Path) -> list[Path]:
    """List the folders of a generated tree.

    Args:
        root: The output directory.

    Returns:
        The folders below it, sorted.
    """
    return sorted(path for path in root.rglob("*") if path.is_dir())


def _image_info(path: Path) -> exif.ImageInfo:
    """Read a generated image the way the scan does: the first ``HEAD_SIZE`` bytes.

    Args:
        path: The image.

    Returns:
        Its metadata.
    """
    return exif.read_image_info(path.read_bytes()[: exif.HEAD_SIZE], path.suffix)


def _has_hangul(text: str) -> bool:
    """Tell whether a text has a precomposed Hangul syllable.

    Args:
        text: Any text.

    Returns:
        Whether a character is in U+AC00-U+D7A3.
    """
    return any("가" <= char <= "힣" for char in text)


# --- file builders ----------------------------------------------------------------------------


def test_jpeg_round_trips_taken_time_and_position() -> None:
    """A JPEG built with a time and a position reads back with both, as the scan stores them."""
    data = make_library.jpeg_bytes("2024:05:03 11:58:21", SEOUL)

    info = exif.read_image_info(data, ".jpg")

    assert info.taken_at == "2024-05-03 11:58:21"
    assert info.latitude == pytest.approx(37.5665, abs=1e-6)
    assert info.longitude == pytest.approx(126.978, abs=1e-6)


def test_jpeg_round_trips_southern_and_western_positions() -> None:
    """Negative latitudes and longitudes keep their sign (``S`` and ``W`` references)."""
    data = make_library.jpeg_bytes("2020:01:02 03:04:05", (-33.8688, -74.006))

    info = exif.read_image_info(data, ".jpg")

    assert info.latitude == pytest.approx(-33.8688, abs=1e-6)
    assert info.longitude == pytest.approx(-74.006, abs=1e-6)


def test_jpeg_with_a_time_only_has_no_position() -> None:
    """Without a position the GPS fields stay empty, the time is still read."""
    info = exif.read_image_info(make_library.jpeg_bytes("2019:12:31 23:59:59", None), ".jpg")

    assert (info.taken_at, info.latitude, info.longitude) == ("2019-12-31 23:59:59", None, None)


def test_jpeg_without_exif_gives_only_its_size() -> None:
    """A JPEG without EXIF has no time and no position, and its frame size is 8 x 8."""
    info = exif.read_image_info(make_library.jpeg_bytes(None, None), ".jpg")

    assert info == exif.ImageInfo(None, None, 8, 8, None, None)


def test_png_gives_its_size() -> None:
    """The PNG is one pixel, read from its header."""
    info = exif.read_image_info(make_library.png_bytes(), ".png")

    assert (info.width, info.height) == (1, 1)


def test_mp4_round_trips_its_creation_time(kodi: fakekodi.State) -> None:
    """The ``mvhd`` creation time reads back as the same moment (UTC process timezone).

    Args:
        kodi: The fake Kodi state, for the timezone.
    """
    kodi.set_timezone("UTC0")

    taken = mp4.read_creation_time(_BytesReader(make_library.mp4_bytes(MP4_2024_05_03)))

    assert taken == "2024-05-03 11:58:21"


# --- the distribution ---------------------------------------------------------------------------


def test_default_distribution_is_the_r19_photo_set() -> None:
    """The defaults plan the R19 set: 10,000 files in 125 leaf folders, 155 folders in all."""
    planned = make_library.plan(make_library.DEFAULT)

    kinds = [file.kind for file in planned.files]
    assert len(planned.files) == 10_000
    assert len(planned.folders) == 155
    assert len({file.rel_path.rsplit("/", 1)[0] for file in planned.files}) == 125
    assert (kinds.count("jpeg"), kinds.count("png"), kinds.count("mp4")) == (8500, 1000, 500)


def test_default_distribution_has_the_r19_exif_shares() -> None:
    """Of the 8,500 JPEGs, 5,100 have GPS and 850 have no EXIF; every MP4 has a time."""
    planned = make_library.plan(make_library.DEFAULT)

    jpegs = [file for file in planned.files if file.kind == "jpeg"]
    assert sum(file.gps is not None for file in jpegs) == 5100
    assert sum(file.taken is None for file in jpegs) == 850
    assert all(file.taken is not None for file in planned.files if file.kind == "mp4")


def test_default_distribution_names_every_tenth_folder_and_file_in_hangul() -> None:
    """15 of the 155 folders and 1,000 of the 10,000 files have Hangul names."""
    planned = make_library.plan(make_library.DEFAULT)

    names = [file.rel_path.rsplit("/", 1)[-1] for file in planned.files]
    folder_names = [folder.rsplit("/", 1)[-1] for folder in planned.folders]
    assert sum(_has_hangul(name) for name in folder_names) == 15
    assert sum(_has_hangul(name) for name in names) == 1000


def test_shares_are_floored() -> None:
    """5.8 videos (0.058 of 100) are 5, not 6."""
    planned = make_library.plan(SMALL._replace(total=100, video_share=0.058))

    assert [file.kind for file in planned.files].count("mp4") == 5


def test_share_just_below_a_whole_number_in_binary_counts_the_whole_number() -> None:
    """0.29 * 100 is 28.999999999999996 in binary floating point; it still means 29 videos."""
    planned = make_library.plan(SMALL._replace(total=100, video_share=0.29))

    assert [file.kind for file in planned.files].count("mp4") == 29


def test_taken_times_are_between_2015_and_2024() -> None:
    """Every planned time is from 2015-01-01 00:00:00 to 2024-12-31 23:59:59 UTC."""
    planned = make_library.plan(make_library.DEFAULT)

    times = [file.taken for file in planned.files if file.taken is not None]
    assert min(times) >= 1_420_070_400  # 2015-01-01 00:00:00 UTC
    assert max(times) <= 1_735_689_599  # 2024-12-31 23:59:59 UTC


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("total", 0),
        ("depth", -1),
        ("fanout", 0),
        ("png_share", -0.1),
        ("video_share", 1.5),
        ("gps_share", 1.01),
        ("no_exif_share", -0.5),
        ("hangul_every", 0),
    ],
)
def test_out_of_range_values_are_rejected(field: str, value: float) -> None:
    """A count below its minimum or a share outside 0-1 is an error.

    Args:
        field: The distribution field.
        value: An invalid value for it.
    """
    values = SMALL._asdict()
    values[field] = value
    with pytest.raises(ValueError, match=field):
        make_library.plan(Distribution(**values))


def test_png_and_video_shares_over_one_are_rejected() -> None:
    """PNG and MP4 together cannot be more than all files."""
    with pytest.raises(ValueError, match="png_share"):
        make_library.plan(SMALL._replace(png_share=0.6, video_share=0.5))


def test_gps_and_no_exif_shares_over_one_are_rejected() -> None:
    """A JPEG cannot have GPS and no EXIF at the same time."""
    with pytest.raises(ValueError, match="gps_share"):
        make_library.plan(SMALL._replace(gps_share=0.8, no_exif_share=0.3))


# --- the generated tree -----------------------------------------------------------------------


def test_generated_tree_has_the_requested_file_count(tmp_path: Path) -> None:
    """20 files are written, spread over the 4 leaf folders (5 each).

    Args:
        tmp_path: pytest's per-test directory.
    """
    make_library.generate(tmp_path / "out", SMALL)

    files = _pictures(tmp_path / "out")
    assert len(files) == 20
    assert sorted(collections.Counter(file.parent for file in files).values()) == [5, 5, 5, 5]


def test_uneven_counts_spread_the_rest_one_per_leaf_folder(tmp_path: Path) -> None:
    """7 files over 4 leaf folders: three folders get 2 and one gets 1.

    Args:
        tmp_path: pytest's per-test directory.
    """
    make_library.generate(tmp_path / "out", SMALL._replace(total=7))

    per_folder = collections.Counter(file.parent for file in _pictures(tmp_path / "out"))
    assert sorted(per_folder.values()) == [1, 2, 2, 2]


def test_files_are_exactly_at_the_requested_depth(tmp_path: Path) -> None:
    """Every file is two folders below the output directory, and there are 2 + 4 folders.

    Args:
        tmp_path: pytest's per-test directory.
    """
    out = tmp_path / "out"
    make_library.generate(out, SMALL)

    depths = {len(file.relative_to(out).parts) - 1 for file in _pictures(out)}
    assert depths == {2}
    assert len(_folders(out)) == 6


def test_depth_zero_puts_every_file_in_the_output_directory(tmp_path: Path) -> None:
    """With no folder level the files are directly in the output directory.

    Args:
        tmp_path: pytest's per-test directory.
    """
    out = tmp_path / "out"
    make_library.generate(out, SMALL._replace(depth=0, total=3))

    assert [file.parent for file in _pictures(out)] == [out, out, out]
    assert _folders(out) == []


def test_generated_kinds_follow_the_shares(tmp_path: Path) -> None:
    """20 files: 2 PNG (10%), 5 MP4 (25%), the other 13 JPEG.

    Args:
        tmp_path: pytest's per-test directory.
    """
    make_library.generate(tmp_path / "out", SMALL)

    suffixes = [file.suffix for file in _pictures(tmp_path / "out")]
    assert (suffixes.count(".png"), suffixes.count(".mp4"), suffixes.count(".jpg")) == (2, 5, 13)


def test_generated_jpegs_are_read_with_the_planned_exif_shares(tmp_path: Path) -> None:
    """Of 13 JPEGs the scan's reader finds 6 positions, 3 without a time, 10 with one.

    Args:
        tmp_path: pytest's per-test directory.
    """
    make_library.generate(tmp_path / "out", SMALL)

    infos = [_image_info(file) for file in _pictures(tmp_path / "out") if file.suffix == ".jpg"]
    assert sum(info.latitude is not None for info in infos) == 6
    assert sum(info.taken_at is None for info in infos) == 3
    assert sum(info.taken_at is not None for info in infos) == 10


def test_generated_positions_are_near_a_listed_city(tmp_path: Path) -> None:
    """Each position read back is within 0.05 degrees of one of the six cities.

    Args:
        tmp_path: pytest's per-test directory.
    """
    cities = [(37.5665, 126.978), (35.1796, 129.0756), (35.6762, 139.6503)]
    cities += [(48.8566, 2.3522), (40.7128, -74.006), (-33.8688, 151.2093)]
    make_library.generate(tmp_path / "out", SMALL)

    infos = [_image_info(file) for file in _pictures(tmp_path / "out") if file.suffix == ".jpg"]
    positions = [(i.latitude, i.longitude) for i in infos if i.latitude is not None]
    for latitude, longitude in positions:
        assert latitude is not None and longitude is not None
        assert any(abs(latitude - a) <= 0.05 and abs(longitude - b) <= 0.05 for a, b in cities)


def test_generated_videos_all_have_a_creation_time(kodi: fakekodi.State, tmp_path: Path) -> None:
    """Every MP4 reads back with a creation time from 2015 to 2024.

    Args:
        kodi: The fake Kodi state, for the timezone.
        tmp_path: pytest's per-test directory.
    """
    kodi.set_timezone("UTC0")
    make_library.generate(tmp_path / "out", SMALL)

    videos = [file for file in _pictures(tmp_path / "out") if file.suffix == ".mp4"]
    times = [mp4.read_creation_time(_BytesReader(file.read_bytes())) for file in videos]
    assert len(times) == 5
    assert all(time is not None and "2015" <= time[:4] <= "2024" for time in times)


def test_hangul_names_round_trip_through_the_file_system(tmp_path: Path) -> None:
    """Every third folder and file has a Hangul NFC name; the files open and read by that name.

    Args:
        tmp_path: pytest's per-test directory.
    """
    out = tmp_path / "out"
    make_library.generate(out, SMALL)

    names = [name for _, dirs, files in os.walk(out) for name in dirs + files]
    hangul = [name for name in names if _has_hangul(name)]
    assert len(hangul) == 2 + 6  # folders 3 and 6 of 6; files 3, 6, ..., 18 of 20
    assert all(unicodedata.is_normalized("NFC", name) for name in hangul)
    hangul_images = [f for f in _pictures(out) if _has_hangul(f.name) and f.suffix != ".mp4"]
    assert hangul_images
    assert all(_image_info(file).width is not None for file in hangul_images)


def test_same_seed_writes_the_same_tree(tmp_path: Path) -> None:
    """Two runs with one seed give the same paths with the same bytes.

    Args:
        tmp_path: pytest's per-test directory.
    """
    make_library.generate(tmp_path / "a", SMALL)
    make_library.generate(tmp_path / "b", SMALL)

    first = {f.relative_to(tmp_path / "a"): f.read_bytes() for f in _pictures(tmp_path / "a")}
    second = {f.relative_to(tmp_path / "b"): f.read_bytes() for f in _pictures(tmp_path / "b")}
    assert first == second


def test_another_seed_writes_another_tree(tmp_path: Path) -> None:
    """A different seed changes which files are which kind or what they hold.

    Args:
        tmp_path: pytest's per-test directory.
    """
    make_library.generate(tmp_path / "a", SMALL)
    make_library.generate(tmp_path / "b", SMALL._replace(seed=8))

    first = {f.relative_to(tmp_path / "a"): f.read_bytes() for f in _pictures(tmp_path / "a")}
    second = {f.relative_to(tmp_path / "b"): f.read_bytes() for f in _pictures(tmp_path / "b")}
    assert first != second


def test_nothing_is_written_outside_the_output_directory(tmp_path: Path) -> None:
    """After a run the parent holds only the output directory.

    Args:
        tmp_path: pytest's per-test directory.
    """
    make_library.generate(tmp_path / "out", SMALL)

    assert [path.name for path in tmp_path.iterdir()] == ["out"]


def test_missing_parent_directory_is_not_created(tmp_path: Path) -> None:
    """The output directory's parent must exist; the tool does not create folders above it.

    Args:
        tmp_path: pytest's per-test directory.
    """
    with pytest.raises(FileNotFoundError):
        make_library.generate(tmp_path / "missing" / "out", SMALL)

    assert list(tmp_path.iterdir()) == []


def test_empty_existing_output_directory_is_used(tmp_path: Path) -> None:
    """An existing empty directory is filled.

    Args:
        tmp_path: pytest's per-test directory.
    """
    (tmp_path / "out").mkdir()

    make_library.generate(tmp_path / "out", SMALL)

    assert len(_pictures(tmp_path / "out")) == 20


def test_non_empty_output_directory_is_refused_and_left_alone(tmp_path: Path) -> None:
    """A directory with someone's files is not touched.

    Args:
        tmp_path: pytest's per-test directory.
    """
    out = tmp_path / "out"
    out.mkdir()
    (out / "mine.jpg").write_bytes(b"keep")

    with pytest.raises(make_library.OutputNotEmpty):
        make_library.generate(out, SMALL)

    assert [path.name for path in out.iterdir()] == ["mine.jpg"]
    assert (out / "mine.jpg").read_bytes() == b"keep"


def test_force_does_not_clear_a_directory_the_tool_did_not_make(tmp_path: Path) -> None:
    """``force`` replaces only an earlier output of this tool (marked by its marker file).

    Args:
        tmp_path: pytest's per-test directory.
    """
    out = tmp_path / "out"
    out.mkdir()
    (out / "mine.jpg").write_bytes(b"keep")

    with pytest.raises(make_library.OutputNotEmpty):
        make_library.generate(out, SMALL, force=True)

    assert (out / "mine.jpg").read_bytes() == b"keep"


def test_force_replaces_an_earlier_output(tmp_path: Path) -> None:
    """A second run with ``force`` leaves exactly the new tree, nothing of the old one.

    Args:
        tmp_path: pytest's per-test directory.
    """
    out = tmp_path / "out"
    make_library.generate(out, SMALL)

    make_library.generate(out, SMALL._replace(total=3, depth=1), force=True)

    assert len(_pictures(out)) == 3
    assert len(_folders(out)) == 2


def test_rerun_without_force_is_refused(tmp_path: Path) -> None:
    """Running twice into one directory without ``force`` fails and keeps the first tree.

    Args:
        tmp_path: pytest's per-test directory.
    """
    out = tmp_path / "out"
    make_library.generate(out, SMALL)
    before = {f: f.read_bytes() for f in _pictures(out)}

    with pytest.raises(make_library.OutputNotEmpty):
        make_library.generate(out, SMALL._replace(seed=8))

    assert {f: f.read_bytes() for f in _pictures(out)} == before


def test_marker_records_the_distribution(tmp_path: Path) -> None:
    """The marker file names the distribution, so a result can cite the set it was measured on.

    Args:
        tmp_path: pytest's per-test directory.
    """
    make_library.generate(tmp_path / "out", SMALL)

    marker = json.loads((tmp_path / "out" / make_library.MARKER).read_text(encoding="utf-8"))
    assert marker["distribution"]["total"] == 20
    assert marker["distribution"]["seed"] == 7


# --- the command line -------------------------------------------------------------------------


def test_command_line_writes_the_requested_tree(tmp_path: Path) -> None:
    """``main`` takes the output directory and the distribution options.

    Args:
        tmp_path: pytest's per-test directory.
    """
    argv = [str(tmp_path / "out"), "--total", "6", "--depth", "1", "--fanout", "3"]

    assert make_library.main(argv) == 0

    assert len(_pictures(tmp_path / "out")) == 6
    assert len(_folders(tmp_path / "out")) == 3


def test_command_line_refuses_a_non_empty_directory(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A refused output directory gives exit status 1 and a message, no traceback.

    Args:
        tmp_path: pytest's per-test directory.
        capsys: Captures the tool's output.
    """
    (tmp_path / "out").mkdir()
    (tmp_path / "out" / "mine.jpg").write_bytes(b"keep")

    assert make_library.main([str(tmp_path / "out"), "--total", "2"]) == 1

    assert "not empty" in capsys.readouterr().err


def test_command_line_rejects_an_invalid_share(tmp_path: Path) -> None:
    """An invalid distribution is a usage error (exit status 2) and writes nothing.

    Args:
        tmp_path: pytest's per-test directory.
    """
    with pytest.raises(SystemExit) as exit_info:
        make_library.main([str(tmp_path / "out"), "--png-share", "2"])

    assert exit_info.value.code == 2
    assert list(tmp_path.iterdir()) == []


def test_runs_as_an_isolated_script(tmp_path: Path) -> None:
    """``python -I tools/perf/make_library.py OUT --total 4`` writes the tree.

    Args:
        tmp_path: pytest's per-test directory.
    """
    result = subprocess.run(
        [sys.executable, "-I", str(MAKE_LIBRARY), str(tmp_path / "out"), "--total", "4"],
        cwd=tmp_path,
        capture_output=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    assert len(_pictures(tmp_path / "out")) == 4


# === measure.py (T083) ========================================================================

KODI_LINE = "2026-11-10 20:00:00.001 T:1001    debug <general>: [script.picturelib] PERF "


def _kodi(line: str) -> str:
    """Prefix a PictureLib ``PERF`` line the way Kodi 20 writes it to ``kodi.log``.

    Args:
        line: The part after ``PERF ``.

    Returns:
        The whole log line.
    """
    return KODI_LINE + line


# --- parsing ----------------------------------------------------------------------------------


def test_parses_a_kodi_log_line() -> None:
    """Metric, fields in order and the duration are read from a whole ``kodi.log`` line."""
    parsed = measure.parse_line(_kodi("scan.folder scheme=smb pictures=80 ms=12.500"))

    assert parsed == measure.PerfLine("scan.folder", {"scheme": "smb", "pictures": "80"}, 12.5)


def test_parses_an_event_line_without_duration() -> None:
    """An event has no ``ms``."""
    parsed = measure.parse_line(_kodi("scan.start targets=1"))

    assert parsed == measure.PerfLine("scan.start", {"targets": "1"}, None)


def test_decodes_percent_encoded_values() -> None:
    """``%XX`` is UTF-8: Hangul, a space and ``=`` come back."""
    parsed = measure.parse_line(_kodi("lookup.request path=/m/%EC%82%AC%EC%A7%84%20a%3Db ms=1.0"))

    assert parsed is not None
    assert parsed.fields == {"path": "/m/사진 a=b"}


def test_tolerates_a_windows_line_end() -> None:
    """A copied log with CRLF line ends parses the same."""
    parsed = measure.parse_line(_kodi("scan.batch files=200 written=200 ms=812.250\r\n"))

    assert parsed == measure.PerfLine("scan.batch", {"files": "200", "written": "200"}, 812.25)


@pytest.mark.parametrize(
    "line",
    [
        "2026-11-10 20:00:00.001 T:1001 debug <general>: [script.picturelib] scan: cannot list x",
        "2026-11-10 20:00:00.001 T:1001 debug <general>: [script.other] PERF scan.folder ms=1.0",
        _kodi("scan.folder junk ms=1.0"),
        _kodi("scan.folder scheme=smb ms=fast"),
        _kodi(""),
        "",
    ],
)
def test_other_and_malformed_lines_are_not_measurements(line: str) -> None:
    """Lines of other addons, other PictureLib lines and broken PERF lines give nothing.

    Args:
        line: The log line.
    """
    assert measure.parse_line(line) is None


# --- statistics -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("values", "expected"),
    [([3.0, 1.0, 2.0], 2.0), ([4.0, 1.0, 3.0, 2.0], 2.5), ([5.0], 5.0)],
)
def test_median_of_odd_and_even_counts(values: list[float], expected: float) -> None:
    """Odd count: the middle value; even count: the mean of the two middle values.

    Args:
        values: The sample.
        expected: Its median, by hand.
    """
    assert measure.median(values) == expected


def test_median_of_nothing_is_an_error() -> None:
    """An empty sample has no median."""
    with pytest.raises(ValueError):
        measure.median([])


@pytest.mark.parametrize(
    ("values", "p", "expected"),
    [
        ([float(v) for v in range(1, 101)], 99, 99.0),  # rank ceil(99.0) = 99
        ([float(v) for v in range(1, 201)], 99, 198.0),  # rank ceil(198.0) = 198
        ([float(v) for v in range(1, 102)], 99, 100.0),  # rank ceil(99.99) = 100
        ([float(v) for v in range(1, 11)], 99, 10.0),  # rank ceil(9.9) = 10, the maximum
        ([7.0], 99, 7.0),
        ([5.0, 1.0, 4.0, 2.0, 3.0], 50, 3.0),  # unsorted; rank ceil(2.5) = 3
        ([1.0, 2.0, 3.0, 4.0], 50, 2.0),  # rank ceil(2.0) = 2
        ([1.0, 2.0, 3.0], 100, 3.0),
        ([1.0, 2.0, 3.0], 1, 1.0),  # rank ceil(0.03) = 1
    ],
)
def test_percentile_is_the_nearest_rank(values: list[float], p: float, expected: float) -> None:
    """The p-th percentile is the smallest value with at least p% of the sample at or below it.

    Args:
        values: The sample.
        p: The percentile.
        expected: The value at rank ``ceil(p * n / 100)``, by hand.
    """
    assert measure.percentile(values, p) == expected


@pytest.mark.parametrize(("values", "p"), [([], 99), ([1.0], 0), ([1.0], 100.5), ([1.0], -1)])
def test_percentile_of_nothing_or_outside_0_to_100_is_an_error(
    values: list[float], p: float
) -> None:
    """No sample, or a percentile not in (0, 100], has no value.

    Args:
        values: The sample.
        p: The percentile.
    """
    with pytest.raises(ValueError):
        measure.percentile(values, p)


def test_summary_has_count_median_p99_and_max() -> None:
    """Four values: median 2.5, the 99th percentile and the maximum are both 4."""
    assert measure.summarize([1.0, 4.0, 2.0, 3.0]) == measure.Summary(4, 2.5, 4.0, 4.0)


# --- the PERF report --------------------------------------------------------------------------


def test_report_rows_group_by_metric_and_fields() -> None:
    """Rows per metric and group, sorted; ``reload`` does not split a group; events are skipped."""
    lines = [
        _kodi("scan.start targets=1"),
        _kodi("scan.folder scheme=smb pictures=80 ms=10.000"),
        _kodi("scan.folder scheme=smb pictures=80 ms=40.000"),
        _kodi("scan.folder scheme=smb pictures=80 ms=20.000"),
        _kodi("lookup.request route=v1/albums id=system.all-albums reload=a items=9 ok=1 ms=100.0"),
        _kodi("lookup.request route=v1/albums id=system.all-albums reload=b items=9 ok=1 ms=300.0"),
        _kodi("lookup.request route=v1/albums id=system.all-media limit=20 items=20 ok=1 ms=50.0"),
        "2026-11-10 20:00:01.000 T:1001 info <general>: something else",
    ]

    rows = measure.report_rows(lines)

    assert rows == [
        measure.ReportRow(
            "lookup.request", "route=v1/albums id=system.all-albums", "album list", 2, 200.0, 300.0
        ),
        measure.ReportRow(
            "lookup.request",
            "route=v1/albums id=system.all-media limit=20",
            "aggregation first response",
            1,
            50.0,
            50.0,
        ),
        measure.ReportRow("scan.folder", "scheme=smb", "diagnostic", 3, 20.0, 40.0),
    ]


@pytest.mark.parametrize(
    ("line", "group", "prd"),
    [
        ("lookup.request route=v1/folders path=/m/a items=80 ok=1", "route=v1/folders path=/m/a",
         "aggregation full completion"),
        ("lookup.request route=v1/lastfolders items=125 ok=1", "route=v1/lastfolders",
         "aggregation full completion"),
        ("lookup.request route=v1/dates limit=20 items=11 ok=1", "route=v1/dates limit=20",
         "aggregation first response"),
        ("lookup.request route=v1/albums items=0 ok=0", "route=v1/albums ok=0", "failed"),
        ("lookup.request route=v1 items=4 ok=1", "route=v1", "-"),
        ("validity.folder scheme=local files=80 ok=1", "scheme=local", "validity check"),
        ("validity.folder scheme=smb files=0 ok=0", "scheme=smb ok=0", "failed"),
        ("validity.files files=100 found=98", "", "diagnostic"),
        ("scan.total folders=155 pictures=10000 added=10000 updated=0 excluded=0 failed=0 "
         "cancelled=0", "kind=changed", "full scan time"),
        ("scan.total folders=155 pictures=10000 added=0 updated=0 excluded=0 failed=0 "
         "cancelled=0", "kind=unchanged", "full scan time"),
        ("scan.total folders=3 pictures=0 added=0 updated=0 excluded=0 failed=0 cancelled=1",
         "kind=cancelled", "failed"),
        ("scan.batch files=200 written=200", "", "diagnostic"),
        ("progress.update", "", "diagnostic"),
    ],
)  # fmt: skip
def test_groups_and_prd_rows_of_each_metric(line: str, group: str, prd: str) -> None:
    """Each line lands in a group and is labelled with its PRD §9.3 row (R19 addendum).

    Args:
        line: The part after ``PERF ``, without ``ms``.
        group: The expected group text.
        prd: The expected PRD label.
    """
    rows = measure.report_rows([_kodi(line + " ms=1.0")])

    assert [(row.group, row.prd) for row in rows] == [(group, prd)]


UUID = "0b5e1c3a-8f2d-4c6e-9a7b-1d2e3f405162"


@pytest.mark.parametrize(
    ("line", "group", "prd"),
    [
        ("route=v1/albums id=system.all-albums items=9 ok=1",
         "route=v1/albums id=system.all-albums", "album list"),
        ("route=v1/albums id=system.all-albums limit=20 items=9 ok=1",
         "route=v1/albums id=system.all-albums limit=20", "album list"),
        ("route=v1/albums items=7 ok=1", "route=v1/albums", "-"),
        ("route=v1/albums list=all items=7 ok=1", "route=v1/albums", "-"),
        ("route=v1/albums id=system.user-albums items=3 ok=1",
         "route=v1/albums id=system.user-albums", "-"),
        ("route=v1/albums id=system.system-albums items=9 ok=1",
         "route=v1/albums id=system.system-albums", "-"),
        ("route=v1/albums id=system.albums-by-years items=2 ok=1",
         "route=v1/albums id=system.albums-by-years", "-"),
        (f"route=v1/albums id={UUID} items=3 ok=1", f"route=v1/albums id={UUID}",
         "aggregation full completion"),
        ("route=v1/albums id=system.recently-added limit=20 items=20 ok=1",
         "route=v1/albums id=system.recently-added limit=20", "aggregation first response"),
        ("route=v1/albums id=system.all-albums-x items=0 ok=1",
         "route=v1/albums id=system.all-albums-x", "aggregation full completion"),
    ],
    ids=["all-albums", "all-albums-limit", "node-root", "old-list-all", "user-albums-node",
         "system-albums-node", "years-node", "user-album", "system-album-limit", "near-miss-id"],
)  # fmt: skip
def test_only_the_all_albums_node_is_the_album_list(line: str, group: str, prd: str) -> None:
    """``id=system.all-albums`` is the album list (T217a); other ``/v1/albums`` requests are not.

    The albums root and the other nodes leave out some or all of the albums, so measuring them as
    "album list" would pass the stage-2 gate on the wrong list; they are no aggregation either.
    An album's ``id`` stays an aggregation, as before. ``list`` is no parameter any more: an old
    ``list=all`` line is the albums root and is not grouped apart.

    Args:
        line: The ``lookup.request`` fields after ``PERF lookup.request``, without ``ms``.
        group: The expected group text.
        prd: The expected PRD label.
    """
    rows = measure.report_rows([_kodi("lookup.request " + line + " ms=1.0")])

    assert [(row.group, row.prd) for row in rows] == [(group, prd)]


def test_format_table_aligns_text_left_and_numbers_right() -> None:
    """Columns two spaces apart, as wide as their widest cell; no trailing spaces."""
    text = measure.format_table(
        ("metric", "n", "max_ms"), [("a.b", "3", "1.000"), ("longer.metric", "10", "12.500")], "lrr"
    )

    assert text.splitlines() == [
        "metric          n  max_ms",
        "a.b             3   1.000",
        "longer.metric  10  12.500",
    ]


def test_report_prints_median_and_max_with_three_decimals() -> None:
    """The report table has one line per row after the header, values in milliseconds."""
    lines = [_kodi("scan.total folders=1 pictures=1 added=1 updated=0 excluded=0 failed=0 "
                   f"cancelled=0 ms={ms}") for ms in ("1000", "3000.5")]  # fmt: skip

    text = measure.format_report(measure.report_rows(lines))

    assert text.splitlines() == [
        "metric      group         prd_9.3         n  median_ms    max_ms",
        "scan.total  kind=changed  full scan time  2   2000.250  3000.500",
    ]


def test_report_of_no_measurements_says_so() -> None:
    """Without PERF lines (debug logging off) the report explains why it is empty."""
    assert "no PERF lines" in measure.format_report([])


def test_lookup_table_has_the_client_round_trip_of_each_url() -> None:
    """One row per URL: repetitions, items of the last answer, median and max round trip."""
    url = "plugin://script.picturelib/v1/albums"

    text = measure.lookup_table([(url, [100.0, 300.0, 200.0], 5)])

    assert text.splitlines() == [
        "url" + " " * 35 + "n  items  median_ms   max_ms",
        url + "  3      5    200.000  300.000",
    ]


def test_lookup_table_hides_url_credentials() -> None:
    """A URL given by hand with ``user:pass@`` in a value is printed with ``<CRED>``."""
    url = "plugin://script.picturelib/v1/folders?path=smb://u:p@nas/x"

    text = measure.lookup_table([(url, [1.0], 0)])

    assert "u:p@" not in text
    assert "smb://<CRED>@nas/x" in text


# --- the probe --------------------------------------------------------------------------------


def test_probe_summary_of_enough_samples() -> None:
    """600 samples are enough; p99 is rank 594 (1.0 here) and the maximum the one stall.

    599 samples of 1 ms and one of 500 ms.
    """
    summary = measure.probe_summary([1.0] * 599 + [500.0], errors=0)

    assert summary == measure.ProbeSummary(600, 1.0, 500.0, 0, True)
    assert "WARNING" not in measure.format_probe(summary)


def test_probe_summary_of_too_few_samples_warns() -> None:
    """599 samples (an idle baseline under 60 s) are not enough for the R19 metric."""
    summary = measure.probe_summary([2.0] * 599, errors=1)

    assert summary == measure.ProbeSummary(599, 2.0, 2.0, 1, False)
    assert "WARNING" in measure.format_probe(summary)


def test_probe_summary_of_no_samples() -> None:
    """No sample: no statistics, and a warning."""
    summary = measure.probe_summary([], errors=0)

    assert summary == measure.ProbeSummary(0, None, None, 0, False)
    assert "WARNING" in measure.format_probe(summary)


def test_probe_of_a_whole_scan_does_not_need_a_full_minute() -> None:
    """A probe that covered a whole scan is the R19 metric however few samples it has."""
    summary = measure.probe_summary([2.0] * 5, errors=0)

    text = measure.format_probe(summary, require_full_minute=False)

    assert text.startswith("GUI probe XBMC.GetInfoBooleans")
    assert "5 samples" in text
    assert "WARNING" not in text


def test_probe_text_has_the_count_p99_and_max() -> None:
    """The printed probe line names the method and carries the three numbers."""
    text = measure.format_probe(measure.ProbeSummary(650, 45.0, 812.5, 2, True))

    assert "XBMC.GetInfoBooleans" in text
    assert "650 samples" in text
    assert "p99 45.000 ms" in text
    assert "max 812.500 ms" in text
    assert "2 errors" in text


@pytest.mark.parametrize(
    ("phase", "line", "expected"),
    [
        (measure.WAITING, _kodi("scan.start targets=1"), measure.RUNNING),
        (measure.RUNNING, _kodi("scan.folder scheme=smb pictures=80 ms=1.0"), measure.RUNNING),
        (
            measure.RUNNING,
            _kodi(
                "scan.total folders=1 pictures=1 added=1 updated=0 excluded=0 "
                "failed=0 cancelled=0 ms=9.0"
            ),
            measure.DONE,
        ),  # fmt: skip
        (
            measure.WAITING,
            _kodi(
                "scan.total folders=1 pictures=0 added=0 updated=0 excluded=0 "
                "failed=0 cancelled=0 ms=9.0"
            ),
            measure.WAITING,
        ),  # fmt: skip
        (measure.WAITING, "2026-11-10 20:00:00.000 T:1 info <general>: x", measure.WAITING),
        (measure.DONE, _kodi("scan.start targets=1"), measure.DONE),
    ],
)
def test_scan_phase_follows_the_start_and_total_lines(phase: str, line: str, expected: str) -> None:
    """The probe window opens at ``scan.start`` and closes at the next ``scan.total``.

    Args:
        phase: The phase before the line.
        line: A new log line.
        expected: The phase after it.
    """
    assert measure.next_phase(phase, line) == expected


def _append(path: Path, text: str) -> None:
    """Append text to a log file, as Kodi does while the tool reads it.

    Args:
        path: The log file.
        text: The text, line ends included.
    """
    with path.open("a", encoding="utf-8") as file:
        file.write(text)


TOTAL_LINE = "scan.total folders=1 pictures=1 added=1 updated=0 excluded=0 failed=0 cancelled=0"


def test_log_tail_reads_only_lines_written_after_it_started(tmp_path: Path) -> None:
    """An earlier scan in the same log does not open the probe window.

    Args:
        tmp_path: pytest's per-test directory.
    """
    log = tmp_path / "kodi.log"
    log.write_text(_kodi("scan.start targets=1") + "\n", encoding="utf-8")
    with log.open(encoding="utf-8") as file:
        tail = measure._LogTail(file)
        before = tail.poll()
        _append(log, _kodi("scan.start targets=1") + "\n")

        assert (before, tail.poll()) == (measure.WAITING, measure.RUNNING)


def test_log_tail_follows_a_scan_to_its_total(tmp_path: Path) -> None:
    """Start, folders, then the total: the phase ends ``done`` and the total line is kept.

    Args:
        tmp_path: pytest's per-test directory.
    """
    log = tmp_path / "kodi.log"
    log.write_text("", encoding="utf-8")
    with log.open(encoding="utf-8") as file:
        tail = measure._LogTail(file)
        _append(log, _kodi("scan.start targets=1") + "\n")
        _append(log, _kodi("scan.folder scheme=smb pictures=80 ms=5.0") + "\n")
        running = tail.poll()
        _append(log, _kodi(TOTAL_LINE + " ms=1234.5") + "\n")

        assert (running, tail.poll()) == (measure.RUNNING, measure.DONE)
    assert tail.total is not None
    assert (tail.total.metric, tail.total.ms) == ("scan.total", 1234.5)


def test_log_tail_waits_for_the_rest_of_a_half_written_line(tmp_path: Path) -> None:
    """A line caught mid-write is read once its end arrives, not as two broken lines.

    Args:
        tmp_path: pytest's per-test directory.
    """
    log = tmp_path / "kodi.log"
    log.write_text("", encoding="utf-8")
    start = _kodi("scan.start targets=1")
    with log.open(encoding="utf-8") as file:
        tail = measure._LogTail(file)
        _append(log, start[:-5])
        half = tail.poll()
        _append(log, start[-5:] + "\n")

        assert (half, tail.poll()) == (measure.WAITING, measure.RUNNING)


# --- requests ---------------------------------------------------------------------------------


def test_r19_urls_follow_the_r19_table_in_order() -> None:
    """The ten R19 lookup targets; ``path`` values are fully percent-encoded (Hangul too)."""
    root = "smb://192.0.2.10/perf"
    leaf = root + "/set-001/모음-010/set-031"

    urls = measure.r19_urls(root, leaf)

    base = "plugin://script.picturelib/v1/"
    encoded_root = "smb%3A%2F%2F192.0.2.10%2Fperf"
    encoded_leaf = encoded_root + "%2Fset-001%2F%EB%AA%A8%EC%9D%8C-010%2Fset-031"
    assert urls == [
        base + "albums?id=system.all-albums",
        base + "albums?id=system.all-media&limit=20",
        base + "albums?id=system.recently-added&limit=20",
        base + "albums?id=system.all-media",
        base + "albums?id=system.recently-added",
        base + f"folders?path={encoded_leaf}&limit=20",
        base + f"folders?path={encoded_leaf}",
        base + f"folders?path={encoded_root}",
        base + "lastfolders",
        base + "dates",
    ]


def test_r19_urls_refuse_paths_with_credentials() -> None:
    """A folder path is an identity key, which never has credentials (constitution III)."""
    with pytest.raises(ValueError, match="credentials"):
        measure.r19_urls("smb://user:pw@nas/perf", "smb://user:pw@nas/perf/set-001")


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("plugin://script.picturelib/v1/albums", "plugin://script.picturelib/v1/albums?reload=t1"),
        ("plugin://script.picturelib/v1/albums?id=a", "plugin://script.picturelib/v1/albums?id=a&reload=t1"),
    ],
)  # fmt: skip
def test_reload_value_is_added_to_each_request(url: str, expected: str) -> None:
    """A fresh ``reload`` value keeps Kodi from reusing an earlier listing.

    Args:
        url: The lookup URL.
        expected: With ``reload=t1``.
    """
    assert measure.with_reload(url, "t1") == expected


@pytest.mark.parametrize(
    ("text", "secrets", "expected"),
    [
        ("401 for kodi:s3cret", ["s3cret"], "401 for kodi:<PASSWORD>"),
        ("open smb://u:p@nas/x failed", [], "open smb://<CRED>@nas/x failed"),
        ("nothing to hide", [""], "nothing to hide"),
    ],
)
def test_mask_hides_the_password_and_url_credentials(
    text: str, secrets: list[str], expected: str
) -> None:
    """Printed text never carries the Kodi password or ``user:pass@`` of a URL.

    Args:
        text: Text to print.
        secrets: The values to hide.
        expected: The printed text.
    """
    assert measure.mask(text, secrets) == expected


# --- arguments and credentials ----------------------------------------------------------------


def test_connection_defaults() -> None:
    """Without options or environment: ``localhost:8080``, user ``kodi``, no password."""
    arguments = measure.parse_args(["probe"], {})

    assert (arguments.host, arguments.port, arguments.user, arguments.password) == (
        "localhost",
        8080,
        "kodi",
        None,
    )


def test_connection_comes_from_the_environment() -> None:
    """``KODI_HOST``, ``KODI_PORT``, ``KODI_USER`` and ``KODI_PASSWORD`` set the connection."""
    environ = {
        "KODI_HOST": "kodi-host",
        "KODI_PORT": "8181",
        "KODI_USER": "me",
        "KODI_PASSWORD": "pw1",
    }

    arguments = measure.parse_args(["probe"], environ)

    assert (arguments.host, arguments.port, arguments.user, arguments.password) == (
        "kodi-host",
        8181,
        "me",
        "pw1",
    )


def test_password_option_overrides_the_environment() -> None:
    """``--password`` wins over ``KODI_PASSWORD``."""
    arguments = measure.parse_args(["--password", "pw2", "probe"], {"KODI_PASSWORD": "pw1"})

    assert arguments.password == "pw2"


@pytest.mark.parametrize("argv", [["lookup"], ["lookup", "--source-root", "/m/p"]])
def test_lookup_without_targets_is_a_usage_error(argv: list[str]) -> None:
    """``lookup`` needs URLs, or both the Source root and a leaf folder for the R19 targets.

    Args:
        argv: The arguments.
    """
    with pytest.raises(SystemExit) as exit_info:
        measure.parse_args(argv, {})

    assert exit_info.value.code == 2


def test_lookup_takes_urls_or_the_r19_folders() -> None:
    """Explicit URLs, or ``--source-root`` with ``--leaf``, are both accepted."""
    by_url = measure.parse_args(["lookup", "plugin://script.picturelib/v1/dates"], {})
    by_folders = measure.parse_args(["lookup", "--source-root", "/m/p", "--leaf", "/m/p/a"], {})

    assert by_url.urls == ["plugin://script.picturelib/v1/dates"]
    assert (by_folders.source_root, by_folders.leaf, by_folders.repeat) == ("/m/p", "/m/p/a", 1)


def test_description_names_the_connection_but_not_the_password() -> None:
    """The header line says a password is set, never what it is."""
    arguments = measure.parse_args(
        ["--host", "kodi-host", "probe"], {"KODI_PASSWORD": "s3cret-xyz"}
    )

    text = measure.describe(arguments)

    assert "http://kodi-host:8080/jsonrpc" in text
    assert "password set" in text
    assert "s3cret-xyz" not in text


def test_description_without_password() -> None:
    """Without a password the header says so."""
    assert "no password" in measure.describe(measure.parse_args(["probe"], {}))


def test_help_never_shows_the_password(capsys: pytest.CaptureFixture[str]) -> None:
    """``--help`` does not print the password from the environment as a default.

    Args:
        capsys: Captures the tool's output.
    """
    with pytest.raises(SystemExit) as exit_info:
        measure.main(["--help"], {"KODI_PASSWORD": "s3cret-xyz"})

    out = capsys.readouterr()
    assert exit_info.value.code == 0
    assert "s3cret-xyz" not in out.out + out.err


def test_report_command_prints_the_table_of_several_logs(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """``report`` reads every log given (one per Kodi start) into one table.

    Args:
        tmp_path: pytest's per-test directory.
        capsys: Captures the tool's output.
    """
    first, second = tmp_path / "kodi-1.log", tmp_path / "kodi-2.log"
    first.write_text(_kodi("validity.folder scheme=smb files=80 ok=1 ms=10.0") + "\n", "utf-8")
    second.write_text(_kodi("validity.folder scheme=smb files=80 ok=1 ms=30.0") + "\n", "utf-8")

    status = measure.main(["report", str(first), str(second)], {"KODI_PASSWORD": "s3cret-xyz"})

    out = capsys.readouterr().out
    assert status == 0
    assert "validity.folder  scheme=smb  validity check  2     20.000  30.000" in out
    assert "s3cret-xyz" not in out


def test_report_command_reports_a_missing_log(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A log that cannot be read is an error message and exit status 1, not a traceback.

    Args:
        tmp_path: pytest's per-test directory.
        capsys: Captures the tool's output.
    """
    status = measure.main(["report", str(tmp_path / "missing.log")], {})

    assert status == 1
    assert "missing.log" in capsys.readouterr().err


def test_error_text_never_shows_the_password(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Every printed error goes through the mask, even one that happens to contain the password.

    Args:
        tmp_path: pytest's per-test directory.
        capsys: Captures the tool's output.
    """
    status = measure.main(
        ["report", str(tmp_path / "s3cret-xyz.log")], {"KODI_PASSWORD": "s3cret-xyz"}
    )

    err = capsys.readouterr().err
    assert status == 1
    assert "s3cret-xyz" not in err
    assert "<PASSWORD>.log" in err


def test_measure_runs_as_an_isolated_script(tmp_path: Path) -> None:
    """``python -I tools/perf/measure.py report LOG`` works without the repository on the path.

    Args:
        tmp_path: pytest's per-test directory.
    """
    log = tmp_path / "kodi.log"
    log.write_text(_kodi("scan.batch files=200 written=200 ms=5.0") + "\n", encoding="utf-8")

    result = subprocess.run(
        [sys.executable, "-I", str(MEASURE), "report", str(log)],
        cwd=tmp_path,
        capture_output=True,
        check=False,
        text=True,
    )

    assert result.returncode == 0, result.stderr
    assert "scan.batch" in result.stdout
