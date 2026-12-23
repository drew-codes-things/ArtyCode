import os
import sys
from pathlib import Path

import pytest

from arty_cli import held_windows, tools

on_windows = pytest.mark.skipif(sys.platform != "win32", reason="holds folders with Windows file handles")


def junction(link: Path, target: Path) -> None:
    import _winapi
    _winapi.CreateJunction(str(target), str(link))


def names_in(folder: Path) -> list[str]:
    return sorted(entry.name for entry in folder.iterdir())


@pytest.fixture
def project(tmp_path):
    folder = tmp_path.resolve() / "project"
    (folder / "src").mkdir(parents=True)
    (folder / "src" / "a.txt").write_text("one\n")
    return folder


@pytest.fixture
def outside(tmp_path):
    folder = tmp_path.resolve() / "outside"
    folder.mkdir()
    (folder / "a.txt").write_text("theirs\n")
    return folder


def test_a_link_met_while_writing_is_told_like_everywhere_else(project, monkeypatch):
    def linked(*_arguments):
        raise held_windows.LinkedFolder(0, held_windows.LINKED)

    monkeypatch.setattr(tools, "WRITES_BENEATH", False)
    monkeypatch.setattr(held_windows, "write_beneath", linked)
    monkeypatch.setattr(held_windows, "remove_beneath", linked)
    with pytest.raises(tools.ToolError, match="nothing was written"):
        tools.write_text_beneath(project / "src" / "a.txt", "two\n", project)
    with pytest.raises(tools.ToolError, match="nothing was written"):
        tools.remove_beneath(project / "src" / "a.txt", project)


class FoldersThatMove:
    def __init__(self, places):
        self.places = places

    def opened(self, path, *_options):
        return path

    def attributes(self, _handle, _path):
        return held_windows.AttributeTag(held_windows.FOLDER_ATTRIBUTE, 0)

    def place_of(self, handle, _path):
        return self.places.get(handle, handle)

    def close_handle(self, _handle):
        pass


@pytest.mark.parametrize("moved, is_refused", [(False, False), (True, True)])
def test_a_folder_reached_through_a_swapped_parent_is_refused(project, outside, monkeypatch, moved, is_refused):
    inner = str(project / "src" / "sub")
    places = {inner: str(outside / "sub")} if moved else {}
    monkeypatch.setattr(held_windows, "FileApi", lambda: FoldersThatMove(places))
    monkeypatch.setattr(held_windows, "refuse_odd_name", lambda name: None)
    folders = held_windows.HeldFolders()
    folders.start(project)
    folders.enter("src", False)
    if is_refused:
        with pytest.raises(held_windows.LinkedFolder):
            folders.enter("sub", False)
    else:
        folders.enter("sub", False)
        assert folders.place == inner


@on_windows
def test_files_are_made_replaced_and_removed_in_new_and_old_folders(project):
    place = project / "new" / "deep \u65e5" / "b.bin"
    for data in (b"", b"one\r\n\x1a\0", b"x" * (held_windows.WRITE_BYTES + 5)):
        tools.write_bytes_beneath(place, data, project)
        assert place.read_bytes() == data and names_in(place.parent) == ["b.bin"]
    tools.remove_beneath(place, project)
    assert names_in(place.parent) == []


@on_windows
@pytest.mark.parametrize("act", [lambda place, root: tools.write_text_beneath(place, "mine\n", root),
                                 tools.remove_beneath])
def test_a_junction_in_the_project_is_not_followed_out_of_it(project, outside, act):
    junction(project / "linked", outside)
    with pytest.raises(tools.ToolError, match="link"):
        act(project / "linked" / "a.txt", project)
    with pytest.raises(held_windows.LinkedFolder):
        held_windows.write_beneath(project, ("linked", "a.txt"), b"mine", "t")
    assert names_in(outside) == ["a.txt"] and (outside / "a.txt").read_text() == "theirs\n"


@on_windows
def test_a_linked_file_is_not_written_through(project, outside):
    (project / "src" / "link.txt").symlink_to(outside / "a.txt")
    with pytest.raises(tools.ToolError, match="link"):
        tools.write_text_beneath(project / "src" / "link.txt", "mine\n", project)
    assert (outside / "a.txt").read_text() == "theirs\n"


@on_windows
def test_a_folder_swapped_after_the_check_and_before_it_is_held_is_refused(project, outside, monkeypatch):
    checked = tools.written_place

    def swapped_after(path, root):
        found = checked(path, root)
        (project / "src").rename(project / "moved")
        junction(project / "src", outside)
        return found

    monkeypatch.setattr(tools, "written_place", swapped_after)
    with pytest.raises(tools.ToolError, match="nothing was written"):
        tools.write_text_beneath(project / "src" / "a.txt", "mine\n", project)
    assert names_in(outside) == ["a.txt"] and (outside / "a.txt").read_text() == "theirs\n"


@on_windows
def test_no_folder_on_the_way_can_be_swapped_while_a_file_is_written(project, outside, monkeypatch):
    (project / "src" / "deep").mkdir()
    blocked, real_replace = [], os.replace

    def swaps_tried(source, target):
        for folder in (project / "src" / "deep", project / "src", project):
            with pytest.raises(OSError):
                folder.rename(folder.with_name("moved"))
            blocked.append(folder.name)
        real_replace(source, target)

    monkeypatch.setattr(held_windows.os, "replace", swaps_tried)
    tools.write_text_beneath(project / "src" / "deep" / "b.txt", "mine\n", project)
    assert blocked == ["deep", "src", "project"]
    assert (project / "src" / "deep" / "b.txt").read_text() == "mine\n"


@on_windows
def test_an_empty_folder_turned_into_a_junction_after_it_was_held_gets_no_text(project, outside, monkeypatch):
    (project / "empty").mkdir()
    monkeypatch.setattr(held_windows.HeldFolders, "inside", lambda folders, name: str(
        (outside if name == "t" else Path(folders.place)) / name))
    with pytest.raises(held_windows.LinkedFolder):
        held_windows.write_beneath(project, ("empty", "b.txt"), b"mine", "t")
    assert names_in(outside) == ["a.txt"] and names_in(project / "empty") == []


@on_windows
def test_a_write_that_fails_leaves_the_file_and_nothing_beside_it(project, monkeypatch):
    def broken(_source, _target):
        raise PermissionError("in use")

    monkeypatch.setattr(held_windows.os, "replace", broken)
    with pytest.raises(PermissionError):
        tools.write_text_beneath(project / "src" / "a.txt", "two\n", project)
    assert names_in(project / "src") == ["a.txt"] and (project / "src" / "a.txt").read_text() == "one\n"


@on_windows
@pytest.mark.parametrize("name", ["a.txt:hidden", "dotted.", "spaced ", "x?.txt"])
def test_names_windows_would_change_are_refused(project, name):
    with pytest.raises(OSError):
        tools.write_text_beneath(project / "src" / name, "mine\n", project)
    assert names_in(project / "src") == ["a.txt"]


@on_windows
def test_a_junction_outside_the_project_is_followed_like_a_link_on_linux(tmp_path, project, outside, monkeypatch):
    monkeypatch.setattr(tools, "is_changeable_by_jobs", lambda folder, root: False)
    junction(tmp_path / "docs", outside)
    tools.write_text_beneath(tmp_path / "docs" / "b.txt", "mine\n", project)
    assert (outside / "b.txt").read_text() == "mine\n"
