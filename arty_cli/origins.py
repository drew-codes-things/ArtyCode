import ipaddress
import socket
import urllib.error
import urllib.request
from urllib.parse import urlsplit

LOOPBACK_HOSTS = ("127.0.0.1", "localhost", "::1", "0.0.0.0")
DEFAULT_PORTS = {"http": 80, "https": 443}
PLAIN_HTTP = "http"
HOME_PREFIX_BITS = 64
HOME_NETWORKS = tuple(ipaddress.ip_network(network) for network in (
    "0.0.0.0/32", "10.0.0.0/8", "100.64.0.0/10", "127.0.0.0/8", "169.254.0.0/16", "172.16.0.0/12", "192.168.0.0/16",
    "::1/128", "fc00::/7", "fe80::/10", "fec0::/10"))
ORDINARY_IPV6 = ipaddress.ip_network("2000::/3")
TUNNELLED_IPV6 = tuple(ipaddress.ip_network(network) for network in ("2001::/32", "2002::/16"))
DISCARD_PORT = 9
UNCLEAR_IN_ADDRESS = "\\@?#"
MOVED_ELSEWHERE = ("{old} sent the request on to {new}, a different address, so it was not followed and the key "
                   "was not sent there; if you trust that address, use it directly")


def ascii_host(host: str) -> str:
    try:
        return host.lower().encode("idna").decode("ascii")
    except UnicodeError:
        return host.lower()


def origin_of(url: str) -> tuple[str, str, int | None]:
    parts = urlsplit(url)
    scheme = parts.scheme.lower()
    return scheme, ascii_host(parts.hostname or ""), parts.port or DEFAULT_PORTS.get(scheme)


def plain_host(host: str) -> str:
    try:
        found = ipaddress.ip_address(host)
    except ValueError:
        return ascii_host(host).removesuffix(".")
    return str(getattr(found, "ipv4_mapped", None) or found)


def place_of(url: str) -> tuple[str, str, int | None, str] | None:
    if any(character in UNCLEAR_IN_ADDRESS or character.isspace() or not character.isprintable() for character in url):
        return None
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return None
    if not parts.hostname:
        return None
    scheme = parts.scheme.lower()
    return scheme, plain_host(parts.hostname), port or DEFAULT_PORTS.get(scheme), parts.path.rstrip("/")


def is_same_address(one: str, other: str) -> bool:
    if one.rstrip("/") == other.rstrip("/"):
        return True
    place = place_of(one)
    return place is not None and place == place_of(other)


def without_userinfo(url: str) -> str:
    parts = urlsplit(url)
    if "@" not in parts.netloc:
        return url
    return parts._replace(netloc=parts.netloc.rpartition("@")[2]).geturl()


def shown_origin(url: str) -> str:
    scheme, host, port = origin_of(url)
    return f"{scheme}://{host}:{port}"


class MovedElsewhere(urllib.error.URLError):
    def __init__(self, old: str, new: str):
        super().__init__(MOVED_ELSEWHERE.format(old=shown_origin(old), new=shown_origin(new)))

    def __str__(self) -> str:
        return str(self.reason)


def checked_move(old: str, new: str) -> None:
    if origin_of(old) != origin_of(new):
        raise MovedElsewhere(old, new)


class SameOriginRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        checked_move(req.full_url, newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def is_on_this_computer(url: str) -> bool:
    return (urlsplit(url).hostname or "") in LOOPBACK_HOSTS


def own_address_towards(address: str) -> str:
    with socket.socket(socket.AF_INET6, socket.SOCK_DGRAM) as unsent:
        unsent.connect((address, DISCARD_PORT))
        return unsent.getsockname()[0]


def shares_our_ipv6_network(address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if address not in ORDINARY_IPV6 or any(address in network for network in TUNNELLED_IPV6):
        return False
    try:
        ours = own_address_towards(str(address)).split("%", 1)[0]
        return address in ipaddress.ip_network(f"{ours}/{HOME_PREFIX_BITS}", strict=False)
    except (OSError, ValueError):
        return False


def leaves_home(address: str) -> bool:
    found = ipaddress.ip_address(address.split("%", 1)[0])
    meant = getattr(found, "ipv4_mapped", None) or found
    return not any(meant in network for network in HOME_NETWORKS) and not shares_our_ipv6_network(meant)


def is_on_home_network(url: str) -> bool:
    try:
        found = {entry[4][0] for entry in socket.getaddrinfo(urlsplit(url).hostname or "", None)}
    except (OSError, UnicodeError):
        return False
    return bool(found) and not any(leaves_home(address) for address in found)


def is_plain_http(url: str) -> bool:
    return urlsplit(url).scheme.lower() == PLAIN_HTTP


def is_reached_without_a_proxy(url: str) -> bool:
    return is_on_this_computer(url) or (is_plain_http(url) and is_on_home_network(url))


def near_home_handlers(url: str) -> list[urllib.request.BaseHandler]:
    is_near = is_on_this_computer(url) or is_on_home_network(url)
    return [urllib.request.ProxyHandler({})] if is_near else []


def opener_near_home(url: str, default: urllib.request.OpenerDirector, *handlers) -> urllib.request.OpenerDirector:
    direct = near_home_handlers(url)
    return urllib.request.build_opener(*handlers, *direct) if direct else default


def same_origin_opener(*handlers, url: str = "") -> urllib.request.OpenerDirector:
    direct = [urllib.request.ProxyHandler({})] if is_reached_without_a_proxy(url) else []
    return urllib.request.build_opener(SameOriginRedirects, *direct, *handlers)


def open_at_origin(request: urllib.request.Request, timeout: float):
    return same_origin_opener(url=request.full_url).open(request, timeout=timeout)


def open_near_home(request: urllib.request.Request, timeout: float):
    url = request.full_url
    return same_origin_opener(*near_home_handlers(url), url=url).open(request, timeout=timeout)


def origin_guard(base_url: str):
    def refuse_other_origin(request) -> None:
        checked_move(base_url, str(request.url))

    return refuse_other_origin
