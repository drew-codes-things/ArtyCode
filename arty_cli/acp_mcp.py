from urllib.parse import urlparse

from arty_cli import mcp
from arty_cli.acp_wire import INVALID_PARAMS, RpcError

EDITOR_SOURCE = "the editor"
STDIO_TYPE, HTTP_TYPE, SSE_TYPE = "stdio", "http", "sse"
MAX_NAME_CHARS = 64
NUL = "\x00"


def refusal(position: int, problem: str) -> RpcError:
    return RpcError(INVALID_PARAMS, f"mcpServers[{position}]: {problem}")


def is_plain_text(value) -> bool:
    return isinstance(value, str) and NUL not in value


def name_of(entry: dict, position: int) -> str:
    name = entry.get("name")
    if not is_plain_text(name) or not name.strip() or len(name) > MAX_NAME_CHARS:
        raise refusal(position, f"needs a name, a text of 1 to {MAX_NAME_CHARS} characters")
    return name


def pairs_of(entry: dict, key: str, position: int) -> dict[str, str]:
    listed = entry.get(key, [])
    if not isinstance(listed, list):
        raise refusal(position, f"{key} must be a list of name and value pairs")
    found = {}
    for pair in listed:
        if not isinstance(pair, dict) or not is_plain_text(pair.get("name")) or not pair["name"] \
                or "=" in pair["name"] or not is_plain_text(pair.get("value")):
            raise refusal(position, f"each of {key} needs a name and a text value, and the name cannot hold an equals sign")
        found[pair["name"]] = pair["value"]
    return found


def stdio_config(entry: dict, name: str, position: int) -> mcp.ServerConfig:
    command, args = entry.get("command"), entry.get("args", [])
    if not is_plain_text(command) or not command.strip():
        raise refusal(position, "command must be the name or path of a program")
    if not isinstance(args, list) or not all(is_plain_text(arg) for arg in args):
        raise refusal(position, "args must be a list of texts")
    return mcp.ServerConfig(name, command, list(args), pairs_of(entry, "env", position), EDITOR_SOURCE)


def http_config(entry: dict, name: str, position: int) -> mcp.ServerConfig:
    url = entry.get("url")
    parts = urlparse(url) if is_plain_text(url) else None
    if parts is None or parts.scheme not in mcp.WEB_SCHEMES or not parts.netloc:
        raise refusal(position, "url must be an http:// or https:// address")
    headers = pairs_of(entry, "headers", position)
    return mcp.ServerConfig(name, "", [], {}, EDITOR_SOURCE, url=url, headers=headers, plain=True)


def server_config(entry, position: int) -> mcp.ServerConfig:
    if not isinstance(entry, dict):
        raise refusal(position, "must be an object")
    name = name_of(entry, position)
    kind = entry.get("type", STDIO_TYPE)
    if kind == STDIO_TYPE:
        return stdio_config(entry, name, position)
    if kind == HTTP_TYPE:
        return http_config(entry, name, position)
    if kind == SSE_TYPE:
        raise refusal(position, "sse servers are not supported; offer the server as stdio or http")
    raise refusal(position, f"type {kind!r} is not one ArtyCode supports; use stdio or http")


def editor_servers(params: dict) -> list[mcp.ServerConfig]:
    listed = params.get("mcpServers", [])
    if not isinstance(listed, list):
        raise RpcError(INVALID_PARAMS, "mcpServers must be a list")
    found: dict[str, mcp.ServerConfig] = {}
    for position, entry in enumerate(listed):
        config = server_config(entry, position)
        if config.name in found:
            raise refusal(position, f"two MCP servers are both called {config.name}")
        found[config.name] = config
    return list(found.values())
