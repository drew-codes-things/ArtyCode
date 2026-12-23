import socket
import urllib.request

import pytest

from arty_cli import authorise, mcp, oauth
from tests.test_local_servers import serving

PROXY_VARIABLES = ("http_proxy", "HTTP_PROXY", "https_proxy", "HTTPS_PROXY")


def use_proxy(monkeypatch, port):
    for name in PROXY_VARIABLES:
        monkeypatch.setenv(name, f"http://127.0.0.1:{port}")
    for name in ("no_proxy", "NO_PROXY"):
        monkeypatch.delenv(name, raising=False)


@pytest.mark.parametrize("url", ["https://127.0.0.2:9", "https://192.168.255.254:9"])
def test_browser_login_to_an_https_address_at_home_skips_the_proxy(monkeypatch, url):
    with socket.create_server(("127.0.0.1", 0)) as proxy:
        proxy.setblocking(False)
        use_proxy(monkeypatch, proxy.getsockname()[1])
        monkeypatch.setattr(authorise, "REQUEST_SECONDS", 1)
        with pytest.raises(authorise.AuthoriseError):
            authorise.post(f"{url}/device/start", {}, {})
        with pytest.raises(BlockingIOError):
            proxy.accept()


def test_browser_sign_in_to_this_computer_skips_the_proxy(monkeypatch):
    with serving() as (proxy_port, proxied):
        with serving() as (port, direct):
            use_proxy(monkeypatch, proxy_port)
            monkeypatch.setattr(oauth, "NO_REDIRECTS", urllib.request.build_opener(oauth.NoRedirects))
            oauth.fetched(f"http://127.0.0.1:{port}/metadata")
    assert proxied == [] and len(direct) == 1


def web_server(url, follows_redirects):
    config = mcp.ServerConfig("near", "", [], {}, "yours", url=url)
    return mcp.WebServer(config, follows_redirects=follows_redirects)


@pytest.mark.parametrize("url", ["https://127.0.0.2:9/mcp", "https://192.168.255.254:9/mcp"])
def test_a_server_at_an_https_address_at_home_is_reached_without_the_proxy(monkeypatch, url):
    with socket.create_server(("127.0.0.1", 0)) as proxy:
        proxy.setblocking(False)
        use_proxy(monkeypatch, proxy.getsockname()[1])
        with pytest.raises(OSError):
            web_server(url, True).opened(urllib.request.Request(url), 1)
        with pytest.raises(BlockingIOError):
            proxy.accept()


@pytest.mark.parametrize("follows_redirects", [True, False])
def test_a_server_on_this_computer_is_reached_without_the_proxy(monkeypatch, follows_redirects):
    with serving() as (proxy_port, proxied):
        with serving() as (port, direct):
            use_proxy(monkeypatch, proxy_port)
            monkeypatch.setattr(mcp, "SIGNED_IN_OPENER", urllib.request.build_opener(mcp.NoRedirects))
            url = f"http://127.0.0.1:{port}/mcp"
            with web_server(url, follows_redirects).opened(urllib.request.Request(url), 5):
                pass
    assert proxied == [] and len(direct) == 1
