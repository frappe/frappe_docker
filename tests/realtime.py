"""Realtime checks against a published frontend, with an independent public Host."""

import asyncio
import json
from contextlib import contextmanager
from http.client import HTTPConnection, HTTPMessage
from http.cookies import SimpleCookie
from typing import Dict, Iterator, Optional, Tuple
from urllib.parse import urlencode

import pytest
from websockets.asyncio.client import connect as async_connect
from websockets.exceptions import InvalidStatus
from websockets.sync.client import ClientConnection, connect

from tests.utils import Compose, local_tls_context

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


def _frontend_websocket(address: str, host: str, origin: str, headers: Dict[str, str]):
    # Connect to the published loopback port while keeping the public Host.
    ip, port = address.rsplit(":", 1)
    return connect(
        f"ws://{host}{WEBSOCKET}",
        address=(ip, int(port)),
        origin=origin,
        additional_headers=headers,
        proxy=None,
    )


@contextmanager
def socketio_session(
    address: str, host: str, site: str, *, origin: str, headers: Dict[str, str]
) -> Iterator[ClientConnection]:
    with _frontend_websocket(address, host, origin, headers) as ws:
        assert ws.recv(timeout=10).startswith("0")
        packet = f"40/{site},"
        ws.send(packet)
        assert ws.recv(timeout=10).startswith(packet)
        yield ws


def check_websocket(
    compose: Compose,
    address: str,
    host: str,
    site: str,
    cookie: str,
    forwarded_proto: str,
) -> None:
    headers = {"Cookie": cookie, "X-Forwarded-Proto": forwarded_proto}
    with socketio_session(
        address, host, site, origin=f"https://{host}", headers=headers
    ) as ws:
        expected = publish_user_event(compose, site)
        assert ws.recv(timeout=10) == expected


def assert_websocket_rejected(
    address: str, host: str, origin: str, forwarded_proto: str
) -> None:
    headers = {"X-Forwarded-Proto": forwarded_proto}
    with pytest.raises(InvalidStatus) as rejected:
        with _frontend_websocket(address, host, origin, headers):
            pytest.fail("Unexpected WebSocket upgrade")
    assert rejected.value.response.status_code == 403


async def check_wss(address: str, host: str) -> None:
    # Let Traefik supply X-Forwarded-Proto on a real TLS upgrade.
    # The synchronous client intermittently timed out during TLS upgrades
    # with both the stock and patched Nginx templates.
    ip, port = address.rsplit(":", 1)
    async with async_connect(
        f"wss://{host}{WEBSOCKET}",
        host=ip,
        port=int(port),
        origin=f"https://{host}",
        ssl=local_tls_context(),
        proxy=None,
    ) as ws:
        opening = await asyncio.wait_for(ws.recv(), timeout=10)
        assert opening.startswith("0")
        assert json.loads(opening[1:])["sid"]
