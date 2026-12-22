import base64
import mimetypes
import os
import re
from pathlib import Path

from arty_cli import attachments, own_files, secret_files, tools

MENTION = re.compile(r"(?<![\w@])@([^\s@]+)")
IMAGE_TYPES = {"image/png", "image/jpeg", "image/gif", "image/webp"}
MAX_IMAGE_BYTES = 5_000_000
TRAILING_MARKS = ".,;:!?)"
LEADS_TO_SECRET = "not attached: {name}: it leads to a file that can hold secrets"
CANT_BE_READ = "not attached: {name}: it can't be read"


def mentioned_names(text: str) -> list[str]:
    return [match.group(1).rstrip(TRAILING_MARKS) for match in MENTION.finditer(text)]


def mentioned_files(text: str, workspace):
    for name in mentioned_names(text):
        try:
            path = workspace.resolve(name)
        except tools.ToolError:
            continue
        if path.is_relative_to(workspace.root) and own_files.is_there_file(path):
            yield name, path


def is_link(name: str, path: Path, workspace) -> bool:
    return path != Path(os.path.abspath(workspace.root / os.path.expanduser(name)))


def is_unasked_secret(name: str, path: Path, workspace, own_names: list[str]) -> bool:
    return (secret_files.is_secret_place(path.relative_to(workspace.root))
            and (name not in own_names or is_link(name, path, workspace)))


def image_part(path) -> dict | None:
    kind = mimetypes.guess_type(path.name)[0]
    if kind not in IMAGE_TYPES or path.stat().st_size > MAX_IMAGE_BYTES:
        return None
    encoded = base64.b64encode(path.read_bytes()).decode("ascii")
    return {"type": "image_url", "image_url": {"url": f"data:{kind};base64,{encoded}"}}


def text_block(name: str, path, workspace) -> str | None:
    try:
        numbered = tools.read_file(workspace, str(path))
    except (tools.ToolError, OSError, ValueError):
        return None
    return f'<file path="{name}">\n{numbered}\n</file>'


def expand(text: str, workspace, refuse=None, picks=()):
    return expand_noting(text, workspace, refuse, picks)[0]


def expand_noting(text: str, workspace, refuse=None, picks=(), own_words: str | None = None):
    attached = attachments.attach(text, workspace, refuse, picks)
    blocks, pictures, own_names = [], [], mentioned_names(text if own_words is None else own_words)
    for name, path in mentioned_files(text, workspace):
        if own_files.is_locked(path):
            attached.notes.append(CANT_BE_READ.format(name=name))
            continue
        if is_unasked_secret(name, path, workspace, own_names):
            attached.notes.append(LEADS_TO_SECRET.format(name=name))
            continue
        picture = image_part(path)
        if picture:
            pictures.append(picture)
            continue
        block = text_block(name, path, workspace)
        if block:
            blocks.append(block)
    combined = "\n\n".join([text, *attached.blocks, *blocks])
    content = combined if not pictures else [{"type": "text", "text": combined}, *pictures]
    return content, attached.notes, attached.paths
