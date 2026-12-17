#!/usr/bin/env python3
import json
import sys
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
OUTPUT_NAME = "Arty-for-VS-Code.vsix"
EXTENSION_FILES = ["package.json", "extension.js", "README.md", "media/arty.svg", "media/panel.css", "media/panel.js"]
LIBRARY_FOLDER = "lib"
LICENSE_SOURCE = REPO / "LICENSE"
LICENSE_TARGET = "LICENSE.txt"
CONTENT_TYPES = (
    '<?xml version="1.0" encoding="utf-8"?>\n'
    '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
    '<Default Extension="json" ContentType="application/json"/>'
    '<Default Extension="js" ContentType="application/javascript"/>'
    '<Default Extension="md" ContentType="text/markdown"/>'
    '<Default Extension="css" ContentType="text/css"/>'
    '<Default Extension="svg" ContentType="image/svg+xml"/>'
    '<Default Extension="txt" ContentType="text/plain"/>'
    '<Default Extension="vsixmanifest" ContentType="text/xml"/>'
    "</Types>\n"
)


def read_manifest(folder: Path) -> dict:
    return json.loads((folder / "package.json").read_text(encoding="utf-8"))


def vsix_manifest(package: dict) -> str:
    engine = package["engines"]["vscode"]
    categories = ",".join(package.get("categories", []))
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<PackageManifest Version="2.0.0" xmlns="http://schemas.microsoft.com/developer/vsx-schema/2011" '
        'xmlns:d="http://schemas.microsoft.com/developer/vsx-schema-design/2011">\n'
        "  <Metadata>\n"
        f"    <Identity Language=\"en-US\" Id={quoteattr(package['name'])} Version={quoteattr(package['version'])} "
        f"Publisher={quoteattr(package['publisher'])}/>\n"
        f"    <DisplayName>{escape(package['displayName'])}</DisplayName>\n"
        f"    <Description xml:space=\"preserve\">{escape(package['description'])}</Description>\n"
        f"    <Categories>{escape(categories)}</Categories>\n"
        "    <GalleryFlags>Public</GalleryFlags>\n"
        "    <Properties>\n"
        f"      <Property Id=\"Microsoft.VisualStudio.Code.Engine\" Value={quoteattr(engine)}/>\n"
        "      <Property Id=\"Microsoft.VisualStudio.Code.ExtensionDependencies\" Value=\"\"/>\n"
        "      <Property Id=\"Microsoft.VisualStudio.Code.ExtensionPack\" Value=\"\"/>\n"
        "      <Property Id=\"Microsoft.VisualStudio.Code.ExtensionKind\" Value=\"workspace\"/>\n"
        "      <Property Id=\"Microsoft.VisualStudio.Code.LocalizedLanguages\" Value=\"\"/>\n"
        "    </Properties>\n"
        f"    <License>extension/{LICENSE_TARGET}</License>\n"
        "  </Metadata>\n"
        '  <Installation><InstallationTarget Id="Microsoft.VisualStudio.Code"/></Installation>\n'
        "  <Dependencies/>\n"
        "  <Assets>\n"
        '    <Asset Type="Microsoft.VisualStudio.Code.Manifest" Path="extension/package.json" Addressable="true"/>\n'
        '    <Asset Type="Microsoft.VisualStudio.Services.Content.Details" Path="extension/README.md" Addressable="true"/>\n'
        f'    <Asset Type="Microsoft.VisualStudio.Services.Content.License" Path="extension/{LICENSE_TARGET}" Addressable="true"/>\n'
        "  </Assets>\n"
        "</PackageManifest>\n"
    )


def extension_members(folder: Path) -> list[tuple[str, Path]]:
    members = [(name, folder / name) for name in EXTENSION_FILES]
    members += [(f"{LIBRARY_FOLDER}/{path.name}", path) for path in sorted((folder / LIBRARY_FOLDER).glob("*.js"))]
    members.append((LICENSE_TARGET, LICENSE_SOURCE))
    missing = [name for name, path in members if not path.is_file()]
    if missing:
        raise FileNotFoundError(f"missing files: {', '.join(missing)}")
    return members


def build(folder: Path, destination: Path) -> Path:
    package = read_manifest(folder)
    with zipfile.ZipFile(destination, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", CONTENT_TYPES)
        archive.writestr("extension.vsixmanifest", vsix_manifest(package))
        for name, path in extension_members(folder):
            archive.write(path, f"extension/{name}")
    return destination


def main(arguments: list[str]) -> int:
    destination = Path(arguments[0]) if arguments else HERE / OUTPUT_NAME
    print(build(HERE, destination))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
