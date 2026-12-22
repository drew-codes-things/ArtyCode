import getpass
import os
import socket
import webbrowser
from dataclasses import replace
from urllib.parse import urlparse

from arty_cli import authorise, brain, local_servers, origins, settings
from arty_cli.screen import Terminal

FAILED = 1
NO_ADDRESS = "For your own Arty brain, ArtyCode needs its address. Set it, then run arty-cli login again:"
HOME_ADDRESS = "http://<brain address>:8081/v1"
ANYWHERE_ADDRESS = "https://<your address>/v1"
ACCESS_NOTE = "with ARTY_ACCESS_CLIENT_ID and ARTY_ACCESS_CLIENT_SECRET too if Cloudflare Access guards it"
OUTSIDE_OPTIONS = ("  Any OpenAI-compatible server (an address and a key):  arty-cli login outside",
                   "  A model server already running on this computer:      arty-cli login local")
OUTSIDE_HINT = "\n".join(("ArtyCode has no model server yet, so nothing was saved. Pick one:", *OUTSIDE_OPTIONS))
NO_ARTY_ADDRESS = "No Arty address is known, so nothing was saved."
ADD_ANOTHER_SERVER = "To add another server instead:"
OUTSIDE_NAME_PROMPT = "A short name for this server (letters, digits, - and _): "
OUTSIDE_ADDRESS_PROMPT = "Server address (such as https://models.example.com/v1): "
OUTSIDE_KEY_PROMPT = "Key for that server: "
BAD_SERVER_NAME = "A server name is 1 to 32 letters, digits, - or _."
NO_SERVERS = "No outside servers are saved. Run `arty-cli login outside` to add one."
PROTOCOL_WORDS = {brain.MESSAGES_PROTOCOL: "Messages API", brain.OPENAI_PROTOCOL: "OpenAI-compatible",
                  "": "kind checked when first used"}
SECRET_PROMPT = "Send the saved Cloudflare Access secret to {url} too? y/N: "
SECRET_KEPT_BACK = ("Nothing was saved. To log in there without that secret, take access_client_id and "
                    "access_client_secret out of {path} first.")
YES_ANSWERS = ("y", "yes")
WEB_SCHEMES = ("http", "https")
MAX_MODELS_SHOWN = 20


def address_help(windows: bool) -> str:
    if windows:
        home, anywhere = f'$env:ARTY_URL = "{HOME_ADDRESS}"', f'$env:ARTY_REMOTE_URL = "{ANYWHERE_ADDRESS}"'
        keep = f'To keep it for new terminals: setx ARTY_URL "{HOME_ADDRESS}"'
    else:
        home, anywhere = f"export ARTY_URL={HOME_ADDRESS}", f"export ARTY_REMOTE_URL={ANYWHERE_ADDRESS}"
        keep = "To keep it, add the line to ~/.bashrc."
    return "\n".join((NO_ADDRESS, f"  At home:        {home}", f"  From anywhere:  {anywhere}",
                      f"                  {ACCESS_NOTE}", f"  {keep}"))


def knows_where_arty_is(current: settings.Settings) -> bool:
    return bool(current.base_url or current.remote_url)


def arty_with_key(terminal: Terminal, current: settings.Settings) -> str:
    return getpass.getpass("Arty API key: ").strip()


def reaches_the_internet(url: str) -> bool:
    host = urlparse(url).hostname or ""
    try:
        found = {entry[4][0] for entry in socket.getaddrinfo(host, None)}
    except (socket.gaierror, UnicodeError):
        return False
    return any(origins.leaves_home(address) for address in found)


def arty_by_authorising(terminal: Terminal, current: settings.Settings) -> str:
    route = (brain.routes(replace(current, base_url="")) or brain.routes(current) or [None])[0]
    if route is None:
        raise authorise.AuthoriseError("Give at least one Arty brain address.")
    if origins.is_plain_http(route.url):
        terminal.note("Authorising over plain http: only do this on your own home network.", "error")
    request = authorise.start(route.url, route.headers)
    terminal.note(f"Approve this computer in Arty. The code is {request.user_code}", "accent")
    terminal.note(f"Opening {request.verify_url} (open it yourself if no browser appears).")
    webbrowser.open(request.verify_url)
    terminal.note("Waiting for you to approve it...")
    return authorise.wait_for_key(route.url, route.headers, request)


def outside_address_problem(address: str) -> str:
    parsed = urlparse(address)
    if parsed.scheme not in WEB_SCHEMES or not parsed.hostname:
        return "The address should start with http:// or https:// and name a server."
    if parsed.username or parsed.password or parsed.query:
        return "Give the plain address, with no user, password or query in it."
    if parsed.scheme == "http" and reaches_the_internet(address):
        return (f"{address} is a public address over plain http, so the key could be read on the way. Use https, "
                "or its number on your home network (such as http://192.168.1.10:8081).")
    return ""


def outside_server(terminal: Terminal) -> int:
    current = settings.load()
    name = input(OUTSIDE_NAME_PROMPT).strip()
    if not settings.SERVER_NAME.match(name):
        terminal.note(f"{BAD_SERVER_NAME} Nothing was saved.", "error")
        return FAILED
    address = input(OUTSIDE_ADDRESS_PROMPT).strip().rstrip("/")
    problem = outside_address_problem(address)
    if problem:
        terminal.note(f"{problem} Nothing was saved.", "error")
        return FAILED
    key = getpass.getpass(OUTSIDE_KEY_PROMPT).strip()
    if not key:
        terminal.note("No key was given. Nothing was saved.", "error")
        return FAILED
    try:
        protocol, listed = brain.detected_outside(address, key)
    except brain.BrainError as error:
        terminal.note(f"{error} Nothing was saved.", "error")
        return FAILED
    if not listed:
        terminal.note(f"{brain.outside_label(address, protocol, name)} listed no models. Nothing was saved.", "error")
        return FAILED
    server = settings.RemoteServer(name, address, key, protocol)
    kept = tuple(each for each in settings.stored_servers() if each.name != name)
    changes = {}
    if not current.has_arty():
        changes["model"] = f"{brain.OUTSIDE_PREFIX}{name}/{listed[0]}"
    saved = settings.remember_servers(kept + (server,), **changes)
    names = ", ".join(f"{brain.OUTSIDE_PREFIX}{name}/{model}" for model in listed)
    terminal.note(f"Saved {name} ({PROTOCOL_WORDS[protocol]}) to {saved}. Its models: {names}. Pick one with /model.",
                  "green")
    return 0


def free_local_name(wanted: str, saved: tuple[settings.RemoteServer, ...]) -> str:
    keyed = {each.name for each in saved if each.key}
    name, number = wanted, 1
    while name in keyed:
        number += 1
        name = f"{wanted}-{number}"
    return name


def local_choice(terminal: Terminal, found: list[local_servers.LocalServer]) -> local_servers.LocalServer | None:
    terminal.note("Model servers answering on this computer:", "accent")
    for number, server in enumerate(found, 1):
        what = ("needs a key (add it with arty-cli login outside)" if server.needs_key
                else f"{PROTOCOL_WORDS[server.protocol]}, {len(server.models)} model(s): {', '.join(server.models[:3])}")
        terminal.note(f"  {number}. port {server.port}: {what}")
    while True:
        answer = input(f"Use which one? 1-{len(found)}, or Enter for none: ").strip()
        if not answer:
            return None
        if answer.isdigit() and 1 <= int(answer) <= len(found):
            return found[int(answer) - 1]


def local_server(terminal: Terminal, found: list[local_servers.LocalServer] | None = None) -> int:
    found = local_servers.scan() if found is None else found
    if not found:
        terminal.note(local_servers.NO_LOCAL_SERVER.format(ports=", ".join(map(str, local_servers.LOCAL_PORTS))),
                      "error")
        return FAILED
    chosen = local_choice(terminal, found)
    if chosen is None:
        return FAILED
    if chosen.needs_key:
        terminal.note("That server wants a key, so nothing was saved. Run arty-cli login outside to give one.", "error")
        return FAILED
    saved_servers = settings.stored_servers()
    server = replace(chosen.remote_server(), name=free_local_name(chosen.name, saved_servers))
    kept = tuple(each for each in saved_servers if each.name != server.name)
    changes = {} if settings.load().has_arty() else {"model": f"{brain.OUTSIDE_PREFIX}{server.name}/{chosen.models[0]}"}
    saved = settings.remember_servers(kept + (server,), **changes)
    names = ", ".join(f"{brain.OUTSIDE_PREFIX}{server.name}/{model}" for model in chosen.models[:MAX_MODELS_SHOWN])
    more = f" and {len(chosen.models) - MAX_MODELS_SHOWN} more" if len(chosen.models) > MAX_MODELS_SHOWN else ""
    terminal.note(f"Saved {server.name} ({PROTOCOL_WORDS[chosen.protocol]}, no key) to {saved}. Its models: "
                  f"{names}{more}. Pick one with /model.", "green")
    return 0


def list_outside_servers(terminal: Terminal) -> int:
    servers = settings.stored_servers()
    if not servers:
        terminal.note(NO_SERVERS, "error")
        return FAILED
    for server in servers:
        terminal.note(f"{server.name}: {server.url} ({PROTOCOL_WORDS.get(server.protocol, 'OpenAI-compatible')})")
    return 0


def remove_outside_server(terminal: Terminal, name: str) -> int:
    servers = settings.stored_servers()
    if name not in {server.name for server in servers}:
        known = ", ".join(server.name for server in servers) or "none"
        terminal.note(f"No outside server is named {name}. Saved servers: {known}. Nothing was changed.", "error")
        return FAILED
    kept = tuple(server for server in servers if server.name != name)
    terminal.note(f"Removed {name} from {settings.remember_servers(kept)}.", "green")
    return 0


LOGIN_CHOICES = (
    ("API key (paste a key made in Arty)", arty_with_key),
    ("Browser login (opens Arty in your browser to approve this computer)", arty_by_authorising),
    ("Another OpenAI-compatible server (its URL and a key, such as an app key)", outside_server),
)


def chosen_login(terminal: Terminal):
    terminal.note("How should ArtyCode log in to Arty?", "accent")
    for number, (label, _handler) in enumerate(LOGIN_CHOICES, 1):
        terminal.note(f"  {number}. {label}")
    while True:
        answer = input(f"Choose 1-{len(LOGIN_CHOICES)}: ").strip()
        if answer.isdigit() and 1 <= int(answer) <= len(LOGIN_CHOICES):
            return LOGIN_CHOICES[int(answer) - 1][1]


def explain_missing_address(terminal: Terminal, current: settings.Settings) -> int:
    address_lines = address_help(os.name == "nt").splitlines()
    if current.is_ready():
        terminal.note(NO_ARTY_ADDRESS, "error")
        lines = [*address_lines, ADD_ANOTHER_SERVER, *OUTSIDE_OPTIONS]
    else:
        first, *rest = OUTSIDE_HINT.splitlines()
        terminal.note(first, "error")
        lines = [*rest, *address_lines]
    for line in lines:
        terminal.note(line, "reset")
    return FAILED


def arty_addresses(current: settings.Settings) -> list[str]:
    return [url for url in (current.base_url, current.remote_url) if url]


def arty_address_problem(current: settings.Settings) -> str:
    for url in arty_addresses(current):
        problem = outside_address_problem(url)
        if problem:
            return f"ArtyCode can't log in to {origins.without_userinfo(url)}. {problem}"
    return ""


def may_send_saved_secret(terminal: Terminal, current: settings.Settings) -> bool:
    stored = settings.stored_settings()
    is_for_a_new_address = bool(stored.access_client_secret and current.remote_url
                                and not origins.is_same_address(current.remote_url, stored.remote_url))
    if not is_for_a_new_address or input(SECRET_PROMPT.format(url=current.remote_url)).strip().lower() in YES_ANSWERS:
        return True
    terminal.note(SECRET_KEPT_BACK.format(path=settings.config_path()), "error")
    return False


def login(terminal: Terminal) -> int:
    current = settings.load()
    if not knows_where_arty_is(current):
        return explain_missing_address(terminal, current)
    handler = chosen_login(terminal)
    if handler is outside_server:
        return outside_server(terminal)
    problem = arty_address_problem(current)
    if problem:
        terminal.note(f"{problem} Nothing was saved.", "error")
        return FAILED
    if not may_send_saved_secret(terminal, current):
        return FAILED
    places = " and ".join(arty_addresses(current))
    terminal.note(f"This login is for {places}, and its key is sent nowhere else.")
    try:
        key = handler(terminal, replace(current, secret_addresses=None))
    except authorise.AuthoriseError as error:
        terminal.note(f"{error} Nothing was saved.", "error")
        return FAILED
    if not key:
        terminal.note("No key was given. Nothing was saved.", "error")
        return FAILED
    saved = settings.remember(api_key=key, base_url=current.base_url, remote_url=current.remote_url)
    terminal.note(f"Saved to {saved}. Arty answers from now on.", "green")
    return 0
