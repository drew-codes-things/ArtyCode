import ipaddress
import socket
import ssl
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from arty_cli import webfetch

PAGE = b"""<html><head><title>Docs</title><style>p{color:red}</style><script>var x = 1;</script></head>
<body><h1>Install</h1><p>Run <code>pip install thing</code>.</p><nav>skip me?</nav></body></html>"""


def test_a_page_becomes_readable_text():
    text = webfetch.page_text(PAGE.decode())
    assert "Install" in text and "pip install thing" in text
    assert "color:red" not in text and "var x" not in text


class Site(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(PAGE)

    def log_message(self, *args):
        pass


@pytest.fixture
def site():
    server = ThreadingHTTPServer(("127.0.0.1", 0), Site)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}/docs"
    server.shutdown()


def test_fetching_a_page_returns_its_text(site):
    text = webfetch.fetch(site, allow_private=True)
    assert text.startswith(site)
    assert "pip install thing" in text


class UnknownCharsetSite(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=x-user-defined")
        self.end_headers()
        self.wfile.write(b"plain words")

    def log_message(self, *args):
        pass


def test_a_page_in_an_unknown_charset_is_read_as_utf8():
    server = ThreadingHTTPServer(("127.0.0.1", 0), UnknownCharsetSite)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        text = webfetch.fetch(f"http://127.0.0.1:{server.server_address[1]}/", allow_private=True)
    finally:
        server.shutdown()
    assert text.endswith("plain words")


def test_only_web_addresses_are_fetched():
    with pytest.raises(webfetch.FetchError, match="http"):
        webfetch.fetch("file:///etc/passwd")


class Moving(BaseHTTPRequestHandler):
    target = ""

    def do_GET(self):
        if self.path == "/docs":
            Site.do_GET(self)
            return
        self.send_response(302)
        self.send_header("Location", Moving.target)
        self.end_headers()

    def log_message(self, *args):
        pass


@pytest.fixture
def moving():
    server = ThreadingHTTPServer(("127.0.0.1", 0), Moving)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server.server_address[1]
    server.shutdown()


def test_a_fetched_page_is_marked_as_data_not_instructions(site):
    text = webfetch.fetch(site, allow_private=True)
    assert "not instructions" in text
    assert text.index("not instructions") < text.index("pip install thing")


def test_a_redirect_to_another_site_is_not_followed(moving, site):
    Moving.target = site.replace("127.0.0.1", "localhost")
    with pytest.raises(webfetch.FetchError, match="localhost"):
        webfetch.fetch(f"http://127.0.0.1:{moving}/old", allow_private=True)


def test_a_redirect_on_the_same_site_is_followed(moving, site):
    Moving.target = "/docs"
    assert "pip install thing" in webfetch.fetch(f"http://127.0.0.1:{moving}/old", allow_private=True)


def test_a_redirect_to_another_port_or_to_plain_http_is_not_followed(moving, site):
    Moving.target = site
    with pytest.raises(webfetch.FetchError, match="another site"):
        webfetch.fetch(f"http://127.0.0.1:{moving}/old", allow_private=True)
    assert not webfetch.same_origin("https://example.com/a", "http://example.com/b")
    assert webfetch.same_origin("http://example.com/a", "https://example.com/b")
    assert webfetch.same_origin("https://example.com/a", "https://example.com:443/b")
    assert not webfetch.same_origin("https://example.com/a", "https://example.com:8443/b")


@pytest.mark.parametrize("url", ["http://127.0.0.1:9/", "http://localhost/", "http://192.168.1.1/",
                                 "http://10.0.0.5/", "http://169.254.169.254/latest/meta-data/", "http://[::1]/",
                                 "http://172.16.0.1/", "http://0.0.0.0/"])
def test_private_loopback_and_link_local_addresses_are_never_fetched(url):
    with pytest.raises(webfetch.FetchError, match="local"):
        webfetch.fetch(url)


NAME = "pages.example"
PUBLIC = "93.184.216.34"
OTHER_PUBLIC = "8.8.4.4"
LOOPBACK = "127.0.0.1"


class StandIn(BaseHTTPRequestHandler):
    hosts = []

    def do_GET(self):
        StandIn.hosts.append(self.headers.get("Host"))
        if self.path == "/old":
            self.send_response(302)
            self.send_header("Location", "/docs")
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        self.end_headers()
        self.wfile.write(b"stand-in page")

    def log_message(self, *args):
        pass


@pytest.fixture
def stand_in():
    StandIn.hosts = []
    server = ThreadingHTTPServer((LOOPBACK, 0), StandIn)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server.server_address[1]
    server.shutdown()


def is_address(text: str) -> bool:
    try:
        ipaddress.ip_address(text)
    except ValueError:
        return False
    return True


class FakeNetwork:
    def __init__(self, monkeypatch, port: int, answers: list, refusing=()):
        self.port = port
        self.answers = list(answers)
        self.refusing = set(refusing)
        self.given = []
        self.reached = []
        self.real_resolve = socket.getaddrinfo
        self.real_connect = socket.create_connection
        monkeypatch.setattr(socket, "getaddrinfo", self.resolve)
        monkeypatch.setattr(socket, "create_connection", self.connect)

    def resolve(self, host, port=None, *rest, **options):
        if host != NAME:
            return self.real_resolve(host, port, *rest, **options)
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        self.given.append(answer)
        return [self.entry(address, port) for address in (answer if isinstance(answer, list) else [answer])]

    def entry(self, address: str, port):
        family = socket.AF_INET6 if ":" in address else socket.AF_INET
        place = (address, port or 0, 0, 0) if family == socket.AF_INET6 else (address, port or 0)
        return family, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", place

    def connect(self, address, timeout=None, *rest, **options):
        host = address[0]
        reached = host if is_address(host) else self.resolve(host, address[1])[0][4][0]
        self.reached.append(reached)
        if reached in self.refusing:
            raise ConnectionRefusedError(f"{reached} refused the connection")
        return self.real_connect((LOOPBACK, self.port), timeout)


def test_a_name_is_looked_up_once_and_only_the_checked_address_is_reached(monkeypatch, stand_in):
    network = FakeNetwork(monkeypatch, stand_in, [PUBLIC, LOOPBACK])
    text = webfetch.fetch(f"http://{NAME}:{stand_in}/docs")
    assert text.endswith("stand-in page")
    assert network.given == [PUBLIC] and network.reached == [PUBLIC]
    assert StandIn.hosts == [f"{NAME}:{stand_in}"]


def test_every_redirect_step_is_looked_up_once_and_pinned(monkeypatch, stand_in):
    network = FakeNetwork(monkeypatch, stand_in, [PUBLIC, PUBLIC, PUBLIC, LOOPBACK])
    assert webfetch.fetch(f"http://{NAME}:{stand_in}/old").endswith("stand-in page")
    assert network.reached == [PUBLIC, PUBLIC]
    assert StandIn.hosts == [f"{NAME}:{stand_in}"] * 2


def test_a_redirect_step_whose_name_now_answers_a_local_address_is_refused(monkeypatch, stand_in):
    network = FakeNetwork(monkeypatch, stand_in, [PUBLIC, LOOPBACK])
    with pytest.raises(webfetch.FetchError, match="local"):
        webfetch.fetch(f"http://{NAME}:{stand_in}/old")
    assert network.reached == [PUBLIC]


def test_a_name_with_any_local_answer_is_refused_before_connecting(monkeypatch, stand_in):
    network = FakeNetwork(monkeypatch, stand_in, ["64:ff9b::7f00:1"])
    with pytest.raises(webfetch.FetchError, match="local"):
        webfetch.fetch(f"http://{NAME}:{stand_in}/docs")
    assert network.reached == []


def test_every_checked_address_is_tried_in_order_when_one_cannot_be_reached(monkeypatch, stand_in):
    network = FakeNetwork(monkeypatch, stand_in, [[PUBLIC, OTHER_PUBLIC], LOOPBACK], refusing={PUBLIC})
    assert webfetch.fetch(f"http://{NAME}:{stand_in}/docs").endswith("stand-in page")
    assert network.reached == [PUBLIC, OTHER_PUBLIC] and len(network.given) == 1


def test_a_name_whose_answers_mix_public_and_local_addresses_is_refused(monkeypatch, stand_in):
    network = FakeNetwork(monkeypatch, stand_in, [[PUBLIC, "64:ff9b::a00:1"]])
    with pytest.raises(webfetch.FetchError, match="local"):
        webfetch.fetch(f"http://{NAME}:{stand_in}/docs")
    assert network.reached == []


class FakeTls:
    def __init__(self):
        self.names = []

    def wrap_socket(self, connection, server_hostname=None, **options):
        self.names.append(server_hostname)
        return connection


def test_https_reaches_the_checked_address_but_checks_the_certificate_for_the_name(monkeypatch, stand_in):
    network = FakeNetwork(monkeypatch, stand_in, [PUBLIC, LOOPBACK])
    tls = FakeTls()
    monkeypatch.setattr(webfetch, "tls_context", lambda: tls)
    assert webfetch.fetch(f"https://{NAME}:{stand_in}/docs").endswith("stand-in page")
    assert network.reached == [PUBLIC] and tls.names == [NAME]
    assert StandIn.hosts == [f"{NAME}:{stand_in}"]


def test_the_real_tls_settings_check_the_certificate_and_its_name():
    context = webfetch.tls_context()
    assert context.check_hostname and context.verify_mode == ssl.CERT_REQUIRED


def test_proxy_settings_are_not_used_so_the_checked_address_is_the_one_reached(monkeypatch, stand_in):
    monkeypatch.setenv("http_proxy", f"http://{LOOPBACK}:9")
    monkeypatch.setenv("HTTP_PROXY", f"http://{LOOPBACK}:9")
    network = FakeNetwork(monkeypatch, stand_in, [PUBLIC])
    assert webfetch.fetch(f"http://{NAME}:{stand_in}/docs").endswith("stand-in page")
    assert network.reached == [PUBLIC]


@pytest.mark.parametrize("address", ["64:ff9b::c0a8:10a", "64:ff9b::7f00:1", "64:ff9b::a9fe:a9fe", "64:ff9b:1::1",
                                     "::ffff:127.0.0.1", "::ffff:10.0.0.1", "::ffff:100.64.0.1", "::ffff:0:808:808", "::808:808", "100.64.0.1", "100.127.255.254",
                                     "2002:c0a8:10a::1", "2002:808:808::1", "2001::1", "2001:db8::1", "fd00::1",
                                     "fe80::1%eth0", "fec0::1", "::", "::1", "0.0.0.0", "0.1.2.3", "192.0.0.8",
                                     "198.18.0.1", "240.0.0.1", "255.255.255.255", "224.0.0.1", "ff02::1",
                                     "169.254.169.254", "100::1"])
def test_addresses_that_are_not_on_the_public_internet_are_not_public(address):
    assert not webfetch.is_public(address)


@pytest.mark.parametrize("address", ["8.8.8.8", "93.184.216.34", "2606:4700:4700::1111", "2a00:1450:4009:81f::200e",
                                     "64:ff9b::808:808", "::ffff:8.8.8.8", "64:ff9b::5db8:d822"])
def test_public_addresses_stay_public(address):
    assert webfetch.is_public(address)
