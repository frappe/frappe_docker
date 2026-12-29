"""End-to-end Flow checks through the Unix socket, Redis, and HTTP callback."""

import json
import time
from urllib.parse import urlencode

from websockets.sync.client import ClientConnection

from tests import realtime
from tests.utils import Compose


def wait_until_ready(compose: Compose, service: str = "backend") -> None:
    # A stale socket can remain on the volume while the daemon restarts.
    response = compose.output(
        "exec",
        "-T",
        service,
        "curl",
        "-fsS",
        "--max-time",
        "5",
        "--retry",
        "60",
        "--retry-delay",
        "1",
        "--retry-all-errors",
        "--retry-max-time",
        "60",
        "--unix-socket",
        "/home/frappe/frappe-bench/flow-server/flow.sock",
        "http://localhost/healthz",
    )
    assert json.loads(response)["ok"] is True


def wait_for_run_end(ws: ClientConnection, site: str, session: str) -> None:
    prefix = f"42/{site},"
    deadline = time.monotonic() + 30
    while (remaining := deadline - time.monotonic()) > 0:
        try:
            packet = ws.recv(timeout=remaining)
        except TimeoutError:
            break
        if packet == "2":  # Engine.IO ping
            ws.send("3")
        elif packet.startswith(prefix):
            event, data = json.loads(packet[len(prefix) :])
            if event == "flow:event" and data["type"] == "run_ended":
                assert data["session_id"] == session
                return
    raise AssertionError(f"No run_ended event for Flow session {session}")


def create_session(compose: Compose, site: str, python_path: str) -> str:
    # The original backend is stopped during the backend-change test.
    wait_until_ready(compose, "queue-short")
    compose("cp", "tests/_create_flow_session.py", "queue-short:/tmp/")
    return compose.output(
        "exec", "-T", "queue-short", python_path, "/tmp/_create_flow_session.py", site
    ).strip()


def check_message(address: str, site: str, cookie: str, session: str) -> None:
    with realtime.socketio_session(
        address, site, site, origin=f"http://{site}", headers={"Cookie": cookie}
    ) as ws:
        # Wait for the subscription acknowledgement before starting the fast mock turn.
        ws.send(f"42/{site},1" + json.dumps(["flow:subscribe", session]))
        ack = ws.recv(timeout=10)
        prefix = f"43/{site},1"
        assert ack.startswith(prefix), ack
        assert json.loads(ack[len(prefix) :])[0]["subscribed"] is True
        _, body = realtime.request(
            address,
            site,
            "/api/method/frappe.flow.api.run",
            headers={
                "Cookie": cookie,
                "Content-Type": "application/x-www-form-urlencoded",
            },
            body=urlencode({"session": session, "message": "Docker integration test"}),
        )
        run = json.loads(body)["message"]["run"]
        wait_for_run_end(ws, site, session)

    # Reading the session would sync it and hide a failed HTTP callback.
    for _ in range(60):
        _, body = realtime.request(
            address, site, f"/api/resource/Flow%20Run/{run}", headers={"Cookie": cookie}
        )
        status = json.loads(body)["data"]["status"]
        if status != "Running":
            break
        time.sleep(0.25)
    assert status == "Completed", (run, status)
