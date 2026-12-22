import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from arty_cli import admin, link_safety

REPOSITORY = Path(__file__).resolve().parents[1]
SCAN_WITHOUT_FOLDER_FLAGS = """
import os, sys
for name in ("O_NOFOLLOW", "O_DIRECTORY"):
    vars(os).pop(name, None)
from arty_cli import review
try:
    review.scanned(sys.argv[1], {})
except review.ReviewError as error:
    print(error)
"""


@pytest.fixture
def no_link_flag(monkeypatch):
    monkeypatch.delattr(os, "O_NOFOLLOW", raising=False)
    monkeypatch.delattr(os, "O_NONBLOCK", raising=False)


@pytest.fixture
def secret(tmp_path):
    place = tmp_path / "secret.txt"
    place.write_text("elsewhere\n")
    return place


def folder_link(link: Path, target: Path) -> None:
    if sys.platform == "win32":
        import _winapi
        _winapi.CreateJunction(str(target), str(link))
    else:
        link.symlink_to(target, target_is_directory=True)


def test_flags_are_the_plain_number_where_every_name_exists():
    assert link_safety.flags("O_WRONLY", "O_CREAT", "O_EXCL") == os.O_WRONLY | os.O_CREAT | os.O_EXCL


def test_a_missing_flag_refuses_to_open_instead_of_counting_as_nothing(monkeypatch, secret):
    monkeypatch.delattr(os, "O_NOFOLLOW", raising=False)
    wanted = link_safety.flags("O_RDONLY", "O_NOFOLLOW")
    for given in (wanted, wanted | os.O_RDONLY, os.O_RDONLY | wanted):
        with pytest.raises(OSError, match="has no O_NOFOLLOW"):
            os.open(secret, given)


def test_a_review_of_a_copy_says_what_is_missing(tmp_path):
    environment = {**os.environ, "PYTHONPATH": str(REPOSITORY)}
    finished = subprocess.run([sys.executable, "-c", SCAN_WITHOUT_FOLDER_FLAGS, str(tmp_path)], env=environment,
                              capture_output=True, text=True)
    assert "has no O_DIRECTORY" in finished.stdout, finished.stderr


def test_a_plain_file_is_read_byte_for_byte_without_the_flag(no_link_flag, tmp_path):
    place = tmp_path / "bytes"
    place.write_bytes(b"one\r\ntwo\x1athree")
    handle = link_safety.opened_to_read(place)
    try:
        assert os.read(handle, 100) == b"one\r\ntwo\x1athree"
    finally:
        os.close(handle)


def test_a_link_is_not_read_through_without_the_flag(no_link_flag, tmp_path, secret):
    link = tmp_path / "link"
    link.symlink_to(secret)
    with pytest.raises(OSError, match="is a link or not a plain file"):
        link_safety.opened_to_read(link)


def test_a_file_swapped_for_a_link_between_the_check_and_the_open_is_not_read(no_link_flag, tmp_path, secret,
                                                                             monkeypatch):
    place, real_open = tmp_path / "file", os.open
    place.write_text("own\n")

    def swapped_first(path, *rest, **options):
        place.unlink()
        place.symlink_to(secret)
        return real_open(path, *rest, **options)

    monkeypatch.setattr(link_safety.os, "open", swapped_first)
    with pytest.raises(OSError, match="changed while it was opened"):
        link_safety.opened_to_read(place)


def test_a_bare_repository_is_still_recognised_without_the_flag(no_link_flag, tmp_path):
    subprocess.run(["git", "init", "-q", "--bare", str(tmp_path / "bare.git")], check=True, capture_output=True)
    assert admin.is_bare_repository(tmp_path / "bare.git")
    assert not admin.is_bare_repository(tmp_path)


def test_a_folder_link_counts_as_a_link_and_a_folder_does_not(tmp_path):
    (tmp_path / "real").mkdir()
    folder_link(tmp_path / "link", tmp_path / "real")
    assert link_safety.is_link(tmp_path / "link")
    assert not link_safety.is_link(tmp_path / "real") and not link_safety.is_link(tmp_path / "missing")
    assert os.path.samefile(link_safety.link_target(tmp_path / "link"), tmp_path / "real")


@pytest.mark.parametrize("target, expected", [("\\\\?\\C:\\elsewhere", True), ("\\\\?\\Volume{0a}\\", False), ("\\\\?\\Volume{0a}\\folder", True)])
def test_a_junction_is_a_link_but_a_mounted_disk_is_a_folder(monkeypatch, target, expected):
    faked = SimpleNamespace(lstat=lambda path: SimpleNamespace(st_reparse_tag=link_safety.JUNCTION_TAG),
                            readlink=lambda path: target, path=SimpleNamespace(islink=lambda path: False))
    monkeypatch.setattr(link_safety, "os", faked)
    assert link_safety.is_link("C:\\tools") is expected


@pytest.mark.parametrize("written, plain", [("\\\\?\\D:\\a", "D:\\a"), ("\\\\?\\UNC\\pc\\share\\a", "\\\\pc\\share\\a"),
                                            ("D:\\a", "D:\\a")])
def test_the_long_path_lead_is_taken_off(written, plain):
    assert link_safety.without_long_lead(written) == plain


def test_a_program_reached_through_a_folder_link_into_the_project_is_not_trusted(tmp_path, monkeypatch):
    project = tmp_path / "project"
    (project / "bin").mkdir(parents=True)
    (project / "bin" / "git.exe").write_text("")
    folder_link(tmp_path / "tools", project / "bin")
    monkeypatch.setattr(admin, "user_can_change", lambda place: False)
    assert not admin.is_trusted_path(str(tmp_path / "tools" / "git.exe"), [project.resolve()])


def test_a_file_without_a_number_is_not_taken_for_the_one_checked(no_link_flag, monkeypatch, secret):
    real = os.lstat(secret)
    unnumbered = SimpleNamespace(st_mode=real.st_mode, st_ino=0, st_dev=real.st_dev)
    monkeypatch.setattr(link_safety.os, "lstat", lambda path: unnumbered)
    monkeypatch.setattr(link_safety.os.path, "samestat", lambda one, other: True)
    with pytest.raises(OSError, match="changed while it was opened"):
        link_safety.opened_after_checking(secret)
