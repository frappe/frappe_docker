"""Realtime checks against a published frontend, with an independent public Host."""

import json
import socket
from contextlib import contextmanager
from http.client import HTTPConnection, HTTPMessage
from http.cookies import SimpleCookie
from typing import Dict, Iterator, Optional, Tuple
from urllib.parse import urlencode

from websockets.sync.client import ClientConnection, connect

from tests.utils import Compose

POLLING = "/socket.io/?EIO=4&transport=polling"
WEBSOCKET = "/socket.io/?EIO=4&transport=websocket"


def request(
    address: str,
    host: str,
    path: str,
    *,
    headers: Optional[Dict[str, str]] = None,
    body: Optional[str] = None,
    status: int = 200,
) -> Tuple[HTTPMessage, str]:
    connection = HTTPConnection(address, timeout=10)
    try:
        connection.request(
            "POST" if body else "GET", path, body, {"Host": host, **(headers or {})}
        )
        response = connection.getresponse()
        data = response.read().decode()
        assert response.status == status, (path, response.status)
        return response.headers, data
    finally:
        connection.close()


def login(address: str, host: str) -> str:
    headers, _ = request(
        address,
        host,
        "/api/method/login",
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        body=urlencode({"usr": "Administrator", "pwd": "admin"}),
    )
    cookies = SimpleCookie()
    for value in headers.get_all("Set-Cookie", []):
        cookies.load(value)
    assert cookies["sid"].value != "Guest"
    return cookies["sid"].OutputString(attrs=[])


def publish_user_event(compose: Compose, site: str) -> str:
    # Joining a namespace alone can also succeed for Guest.
    event = {
        "namespace": site,
        "room": "user:Administrator",
        "event": "realtime_test",
        "message": "ok",
    }
    compose.exec("redis-queue", "redis-cli", "publish", "events", json.dumps(event))
    return f'42/{site},["realtime_test","ok"]'


def check_polling(
    compose: Compose, address: str, host: str, site: str, cookie: str
) -> None:
    # A same-origin GET can omit Origin. Connect to the site namespace as well
    # as opening Engine.IO, because authentication happens at namespace connect.
    headers = {"Cookie": cookie}
    _, opening = request(address, host, POLLING, headers=headers)
    assert opening.startswith("0")
    path = f"{POLLING}&sid={json.loads(opening[1:])['sid']}"
    packet = f"40/{site},"
    request(
        address,
        host,
        path,
        headers={**headers, "Content-Type": "text/plain", "Origin": f"http://{host}"},
        body=packet,
    )
    _, connected = request(address, host, path, headers=headers)
    assert connected.startswith(packet), connected
    expected = publish_user_event(compose, site)
    _, received = request(address, host, path, headers=headers)
    assert received == expected
    request(address, host, path, headers=headers, body="1")


@contextmanager
def websocket(
    address: str, host: str, site: str, cookie: str, *, scheme: str = "http"
) -> Iterator[ClientConnection]:
    ip, port = address.rsplit(":", 1)
    with connect(
        f"ws://{host}{WEBSOCKET}",
        sock=socket.create_connection((ip, int(port)), timeout=10),
        origin=f"{scheme}://{host}",
        additional_headers={"Cookie": cookie, "X-Forwarded-Proto": scheme},
        proxy=None,
    ) as ws:
        assert ws.recv(timeout=10).startswith("0")
        packet = f"40/{site},"
        ws.send(packet)
        assert ws.recv(timeout=10).startswith(packet)
        yield ws


def check_websocket(
    compose: Compose, address: str, host: str, site: str, cookie: str
) -> None:
    with websocket(address, host, site, cookie, scheme="https") as ws:
        expected = publish_user_event(compose, site)
        assert ws.recv(timeout=10) == expected
