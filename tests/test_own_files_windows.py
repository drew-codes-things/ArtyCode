import sys
from pathlib import Path

import pytest

from arty_cli import own_files

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="junctions and letter case are about Windows")


def junction(target: Path, place: Path) -> None:
    import _winapi
    _winapi.CreateJunction(str(target), str(place))


def test_a_junction_inside_the_project_works_and_one_that_leaves_it_is_refused(tmp_path):
    root = (tmp_path / "Project").resolve()
    (root / "docs").mkdir(parents=True)
    (root / "docs" / "SKILL.md").write_text("Fine.\n")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "SKILL.md").write_text("Not mine.\n")
    junction(root / "docs", root / "inside")
    junction(outside, root / "leaving")
    found = own_files.read(root, root / "inside" / "SKILL.md")
    assert found.text.strip() == "Fine." and found.linked and found.place == "docs/SKILL.md"
    with pytest.raises(own_files.Refused):
        own_files.read(root, root / "leaving" / "SKILL.md")


def test_letter_case_does_not_make_a_plain_file_look_like_a_link(tmp_path):
    root = (tmp_path / "Project").resolve()
    root.mkdir()
    (root / "arty.md").write_text("Fine.\n")
    assert own_files.read(root, root / "ARTY.md").linked is False
    assert own_files.read(Path(str(root).upper()), Path(str(root).upper()) / "ARTY.md").linked is False
