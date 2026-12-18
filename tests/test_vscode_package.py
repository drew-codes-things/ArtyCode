import json
import zipfile
from pathlib import Path

import pytest

FOLDER = Path(__file__).resolve().parent.parent / "editors" / "vscode"


@pytest.fixture
def packager():
    import importlib.util

    spec = importlib.util.spec_from_file_location("package_vsix", FOLDER / "package_vsix.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_vsix_holds_the_manifest_content_types_and_extension_files(packager, tmp_path):
    built = packager.build(FOLDER, tmp_path / "out.vsix")
    with zipfile.ZipFile(built) as archive:
        names = set(archive.namelist())
        assert {"[Content_Types].xml", "extension.vsixmanifest", "extension/package.json", "extension/extension.js"} <= names
        assert "extension/lib/client.js" in names
        package = json.loads(archive.read("extension/package.json"))
        manifest = archive.read("extension.vsixmanifest").decode()
    assert f'Version="{package["version"]}"' in manifest
    assert package["engines"]["vscode"] in manifest


def test_every_file_the_extension_requires_is_packaged(packager, tmp_path):
    import re

    with zipfile.ZipFile(packager.build(FOLDER, tmp_path / "out.vsix")) as archive:
        names = set(archive.namelist())
        sources = [archive.read(name).decode() for name in names if name.endswith(".js") and "/media/" not in name]
    wanted = {m for text in sources for m in re.findall(r"require\('(\./[^']+)'\)", text)}
    for relative in wanted:
        stem = relative[2:]
        assert any(name in (f"extension/{stem}.js", f"extension/lib/{stem.split('/')[-1]}.js") for name in names), relative



def test_ask_arty_about_this_is_a_command_and_an_editor_menu_entry():
    manifest = json.loads((FOLDER / "package.json").read_text())
    commands = {entry["command"]: entry["title"] for entry in manifest["contributes"]["commands"]}
    assert commands["arty.askAboutSelection"] == "Ask Arty about this"
    menu = manifest["contributes"]["menus"]["editor/context"]
    assert [entry["command"] for entry in menu] == ["arty.askAboutSelection"]
    assert "arty.askAboutSelection" in (FOLDER / "extension.js").read_text()
    assert "onCommand:arty.askAboutSelection" in manifest["activationEvents"]
