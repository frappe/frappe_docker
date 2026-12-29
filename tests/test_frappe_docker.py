import asyncio
import json
import os
import subprocess
from pathlib import Path
from typing import Any

import pytest

from tests import flow, realtime
from tests.conftest import S3ServiceResult
from tests.utils import (
    Compose,
    assert_oauth_return_url,
    check_url_content,
    wait_for_frontend,
    wait_for_url,
)

BACKEND_SERVICES = (
    "backend",
    "queue-short",
    "queue-long",
    "scheduler",
)


def test_wkhtmltopdf_installation(compose: Compose, python_path: str):
    expected = os.getenv("INSTALL_WKHTMLTOPDF", "true") != "false"
    compose.exec(
        "backend",
        python_path,
        "-c",
        f"import shutil; assert bool(shutil.which('wkhtmltopdf')) == {expected}",
    )
    if expected:
        compose.exec("backend", "wkhtmltopdf", "--version")


@pytest.mark.parametrize("service", BACKEND_SERVICES)
def test_links_in_backends(service: str, compose: Compose, python_path: str):
    filename = "_check_connections.py"
    compose("cp", f"tests/{filename}", f"{service}:/tmp/")
    compose.exec(service, python_path, f"/tmp/{filename}")


def index_cb(text: str):
    if "404 page not found" not in text:
        return text[:200]


def api_cb(text: str):
    if '"message"' in text:
        return text


def assets_cb(text: str):
    if text:
        return text[:200]


@pytest.fixture
def proxy_address(compose: Compose) -> str:
    # The ERPNext setup replaces the stack and gets a new loopback port.
    return compose.output("port", "proxy", "80").strip()


@pytest.mark.parametrize(
    ("url", "callback"), (("/", index_cb), ("/api/method/ping", api_cb))
)
def test_endpoints(url: str, callback: Any, frappe_site: str, proxy_address: str):
    check_url_content(
        url=f"http://{proxy_address}{url}", callback=callback, site_name=frappe_site
    )


@pytest.mark.skipif(
    os.getenv("FRAPPE_VERSION", "")[:3] == "v12", reason="v12 doesn't have the asset"
)
def test_assets_endpoint(frappe_site: str, proxy_address: str):
    check_url_content(
        url=f"http://{proxy_address}/assets/frappe/images/frappe-framework-logo.svg",
        callback=assets_cb,
        site_name=frappe_site,
    )


@pytest.mark.parametrize(
    ("config", "backend", "expected"),
    [
        pytest.param(None, None, "http://backend:8000/check", id="compose"),
        pytest.param(
            {"webserver_host": "accounts-gunicorn", "webserver_port": 8765},
            "",
            "http://accounts-gunicorn:8765/check",
            id="helm",
        ),
        pytest.param(
            {"webserver_host": "[::1]", "webserver_port": "8000"},
            "",
            "http://[::1]:8000/check",
            id="manual-ipv6",
        ),
        pytest.param({}, "", None, id="unmigrated"),
        pytest.param({"webserver_host": "backend"}, "", None, id="missing-port"),
        pytest.param({"webserver_port": 8000}, "", None, id="missing-host"),
        pytest.param(
            {"webserver_host": "backend", "webserver_port": "08000"},
            "",
            None,
            id="zero-padded-port",
        ),
        pytest.param(
            {"webserver_host": "127.1", "webserver_port": 8000},
            "",
            None,
            id="ambiguous-ip",
        ),
        pytest.param(
            {"webserver_host": "bad-name-", "webserver_port": 8000},
            "",
            None,
            id="invalid-host",
        ),
        pytest.param(None, "other-gunicorn:8000", None, id="stale-host"),
        pytest.param(None, "backend:8765", None, id="stale-port"),
    ],
)
def test_realtime_image_entrypoint(
    compose: Compose, tmp_path: Path, config, backend, expected
):
    # Exercise the stock Node command without opening a socket. The first
    # case reads the real configurator output from the shared sites volume.
    bench = "/home/frappe/frappe-bench"
    script = f"{bench}/apps/frappe/socketio.js"
    probe = tmp_path / "socketio.js"
    probe.write_text("""
const { get_url } = require("./realtime/utils");
const socket = { request: { headers: { origin: "https://portal.example.test" } } };
console.log(get_url(socket, "/check"));
""")
    args = [
        "run",
        "--rm",
        "--no-deps",
        "-T",
        "--user",
        "1000680000:0",
        "-v",
        f"{probe}:{script}:ro",
    ]
    if config is not None:
        settings = tmp_path / "common_site_config.json"
        settings.write_text(json.dumps(config))
        args.extend(("-v", f"{settings}:{bench}/sites/common_site_config.json:ro"))
    if backend is not None:
        args.extend(("-e", f"BACKEND={backend}"))
    args.extend(("websocket", "node", script))
    if expected is None:
        with pytest.raises(subprocess.CalledProcessError) as failed:
            compose.output(*args)
        assert "Run the updated configurator" in failed.value.stderr
    else:
        assert compose.output(*args).splitlines()[-1] == expected


@pytest.mark.parametrize(
    "backend",
    [
        "new-host:08000",
        "new-host:0",
        "new-host:65536",
        "new-host",
        "http://new-host:80",
    ],
)
def test_invalid_backend_preserves_settings(compose: Compose, backend: str):
    def settings():
        return compose.output(
            "exec", "-T", "backend", "cat", "sites/common_site_config.json"
        )

    before = settings()
    with pytest.raises(subprocess.CalledProcessError) as failed:
        compose.output(
            "run", "--rm", "--no-deps", "-T", "-e", f"BACKEND={backend}", "configurator"
        )
    assert "BACKEND requires" in failed.value.stderr
    assert settings() == before


def test_invalid_update_keeps_services_running(compose: Compose, monkeypatch, capfd):
    running = ("ps", "--status", "running", "-q")
    before = set(compose.output(*running).splitlines())
    monkeypatch.setenv("BACKEND", "backend:08000")
    with pytest.raises(subprocess.CalledProcessError):
        compose.apply_config()
    assert "BACKEND requires" in capfd.readouterr().err
    assert before and set(compose.output(*running).splitlines()) == before
    flow.wait_until_ready(compose)


@pytest.fixture(scope="class")
def realtime_frontend(compose: Compose, frappe_site: str, tmp_path_factory):
    root = tmp_path_factory.mktemp("realtime")
    alias = "alias.example.test"
    mapping = root / "aliases.conf"
    mapping.write_text(f"{alias} {frappe_site};\n")
    override = root / "frontend.json"
    frontend = {
        "ports": [{"target": 8080, "host_ip": "127.0.0.1"}],
        "environment": {"TRUST_UPSTREAM_FORWARDED_PROTO": "on"},
    }
    override.write_text(json.dumps({"services": {"frontend": frontend}}))
    files = ("-f", "overrides/compose.site-aliases.yaml", "-f", str(override))
    with pytest.MonkeyPatch.context() as environment:
        environment.setenv("SITE_ALIASES_FILE", str(mapping))
        try:
            compose(*files, "up", "-d", "--no-deps", "frontend")
            address = compose.output(*files, "port", "frontend", "8080").strip()
            wait_for_frontend(f"http://{address}", alias)
            yield address, alias
        finally:
            compose("up", "-d", "--no-deps", "frontend")


@pytest.fixture(scope="class", params=["site", "alias:8443"])
def realtime_session(request, realtime_frontend, frappe_site: str):
    address, alias = realtime_frontend
    host = frappe_site if request.param == "site" else f"{alias}:8443"
    return address, host, realtime.login(address, host)


class TestRealtime:
    def test_public_link(self, compose: Compose, frappe_site: str, python_path: str):
        # OAuth redirects use request.url. Exercise links generated outside a request too.
        compose.exec(
            "backend",
            python_path,
            "-c",
            """
import os
import sys
import frappe
from frappe.utils import get_url

frappe.init(site=sys.argv[1], sites_path=os.path.abspath("sites"))
frappe.local.conf.host_name = "https://portal.example.test"
url = get_url("/app")
assert url == "https://portal.example.test/app", url
""",
            frappe_site,
        )

    def test_alias_oauth_return_url(self, realtime_frontend):
        address, alias = realtime_frontend
        assert_oauth_return_url(
            f"http://{address}", alias, "https", {"X-Forwarded-Proto": "https"}
        )

    def test_polling_authentication(
        self, realtime_session, compose: Compose, frappe_site: str
    ):
        address, host, cookie = realtime_session
        realtime.check_polling(compose, address, host, frappe_site, cookie)

    @pytest.mark.parametrize("forwarded_proto", ["https", "wss"])
    def test_websocket_authentication(
        self, realtime_session, compose: Compose, frappe_site: str, forwarded_proto: str
    ):
        address, host, cookie = realtime_session
        realtime.check_websocket(
            compose, address, host, frappe_site, cookie, forwarded_proto
        )

    @pytest.mark.parametrize(
        ("host", "origin", "scheme"),
        [
            ("ALIAS.example.test:80", "http://alias.example.test", "http"),
            ("alias.example.test", "http://ALIAS.example.test:80", "http"),
            ("alias.example.test:443", "https://alias.example.test", "https"),
            ("alias.example.test", "https://ALIAS.example.test:443", "https"),
            ("ALIAS.example.test:8443", "https://alias.example.test:8443", "https"),
        ],
    )
    def test_equivalent_origin(self, realtime_frontend, host, origin, scheme):
        address, _ = realtime_frontend
        headers = {"Origin": origin, "X-Forwarded-Proto": scheme}
        _, opening = realtime.request(address, host, realtime.POLLING, headers=headers)
        assert opening.startswith("0")

    @pytest.fixture(
        params=[
            "null",
            "https://sibling.example.test",
            "http://{host}",
            "https://{host}:8443",
            "https://{host}:80",
            "https://{host}.other.test",
            "https://{host}/path",
        ],
    )
    def foreign_origin(self, request, realtime_frontend):
        _, host = realtime_frontend
        return request.param.format(host=host)

    def test_polling_rejects_foreign_origin(self, realtime_frontend, foreign_origin):
        address, host = realtime_frontend
        headers = {"Origin": foreign_origin, "X-Forwarded-Proto": "https"}
        realtime.request(address, host, realtime.POLLING, headers=headers, status=403)

    @pytest.mark.parametrize("forwarded_proto", ["https", "wss"])
    def test_websocket_rejects_foreign_origin(
        self, realtime_frontend, foreign_origin, forwarded_proto: str
    ):
        address, host = realtime_frontend
        realtime.assert_websocket_rejected(
            address, host, foreign_origin, forwarded_proto
        )


def test_flow_server_health_and_restart(compose: Compose):
    flow.wait_until_ready(compose)
    compose("restart", "flow-server")
    for service in ("backend", "queue-short", "queue-long"):
        flow.wait_until_ready(compose, service)


def test_flow_multi_bench_network(compose: Compose, monkeypatch):
    monkeypatch.setenv("ROUTER", "flow-test")
    config = compose.output(
        "-f", "overrides/compose.multi-bench.yaml", "config", "--format", "json"
    )
    services = json.loads(config)["services"]
    assert set(services["flow-server"]["networks"]) == {"bench-network"}


def test_backend_change(
    compose: Compose,
    frappe_site: str,
    proxy_address: str,
    python_path: str,
    monkeypatch,
):
    # Flow stores the callback URL in each session. Exercise both directions.
    cookie = realtime.login(proxy_address, frappe_site)
    original = flow.create_session(compose, frappe_site, python_path)
    flow.check_message(proxy_address, frappe_site, cookie, original)
    # The replacement must also answer on the bench's stable backend alias.
    target = f"{compose.project_name}-alternate"
    compose(
        "run", "-d", "--rm", "--no-deps", "--use-aliases", "--name", target, "backend"
    )
    try:
        with monkeypatch.context() as environment:
            environment.setenv("BACKEND", f"{target}:8000")
            # A partial deployment can run the configurator ahead of the other services.
            compose("up", "-d", "frontend")
            compose.apply_config()
            compose("stop", "backend")
            wait_for_frontend(f"http://{proxy_address}", frappe_site)
            cookie = realtime.login(proxy_address, frappe_site)
            realtime.check_polling(
                compose, proxy_address, frappe_site, frappe_site, cookie
            )
            flow.wait_until_ready(compose, "queue-short")
            flow.check_message(proxy_address, frappe_site, cookie, original)
            replacement = flow.create_session(compose, frappe_site, python_path)
            flow.check_message(proxy_address, frappe_site, cookie, replacement)
    finally:
        subprocess.run(["docker", "rm", "-f", target], check=True)
        compose.apply_config()
        wait_for_frontend(f"http://{proxy_address}", frappe_site)
    flow.wait_until_ready(compose)
    flow.check_message(proxy_address, frappe_site, cookie, replacement)


def test_redis_queue_change(
    compose: Compose, frappe_site: str, proxy_address: str, python_path: str
):
    override = ("-f", "tests/compose.redis-switch.yaml")
    try:
        # Start a single consumer first so the configurator has finished writing.
        compose(*override, "up", "-d", "flow-server")
        compose.apply_config(*override)
        # A stale publisher and subscriber could still agree on the old queue.
        compose("stop", "redis-queue")
        wait_for_frontend(f"http://{proxy_address}", frappe_site)
        cookie = realtime.login(proxy_address, frappe_site)
        session = flow.create_session(compose, frappe_site, python_path)
        flow.check_message(proxy_address, frappe_site, cookie, session)
    finally:
        compose.apply_config()
        compose(*override, "rm", "-s", "-f", "-v", "alternate-queue")
        wait_for_frontend(f"http://{proxy_address}", frappe_site)


def test_files_reachable(
    frappe_site: str, tmp_path: Path, compose: Compose, proxy_address: str
):
    content = "lalala\n"
    file_path = tmp_path / "testfile.svg.txt"

    with file_path.open("w") as f:
        f.write(content)

    compose(
        "cp",
        str(file_path),
        f"backend:/home/frappe/frappe-bench/sites/{frappe_site}/public/files/",
    )

    with wait_for_url(
        url=f"http://{proxy_address}/files/{file_path.name}",
        site_name=frappe_site,
    ) as response:
        assert response.read().decode() == content
        assert "Content-Disposition" not in response.headers


@pytest.mark.parametrize("extension", ("html", "HTML", "SvG", "SVGZ", "XHTML", "SHTML"))
def test_public_attachment_security_headers(
    extension: str,
    frappe_site: str,
    tmp_path: Path,
    compose: Compose,
    proxy_address: str,
):
    file_path = tmp_path / f"testfile.{extension}"
    file_path.write_text("Frappe Docker public attachment test fixture\n")

    compose(
        "cp",
        str(file_path),
        f"backend:/home/frappe/frappe-bench/sites/{frappe_site}/public/files/",
    )

    response = wait_for_url(
        url=f"http://{proxy_address}/files/{file_path.name}",
        site_name=frappe_site,
    )

    assert response.headers["Content-Disposition"] == "attachment"
    assert response.headers["X-Frame-Options"] == "SAMEORIGIN"
    assert response.headers["X-Content-Type-Options"] == "nosniff"


@pytest.mark.parametrize("service", BACKEND_SERVICES)
@pytest.mark.usefixtures("frappe_site")
def test_frappe_connections_in_backends(
    service: str, python_path: str, compose: Compose
):
    filename = "_ping_frappe_connections.py"
    compose("cp", f"tests/{filename}", f"{service}:/tmp/")
    compose.exec(
        "-w",
        "/home/frappe/frappe-bench/sites",
        service,
        python_path,
        f"/tmp/{filename}",
    )


def test_push_backup(
    frappe_site: str,
    s3_service: S3ServiceResult,
    compose: Compose,
):
    restic_password = "secret"
    compose.bench("--site", frappe_site, "backup", "--with-files")
    restic_args = [
        f"--env=RESTIC_REPOSITORY=s3:{s3_service.endpoint_url}/{s3_service.bucket}",
        f"--env=AWS_ACCESS_KEY_ID={s3_service.access_key}",
        f"--env=AWS_SECRET_ACCESS_KEY={s3_service.secret_key}",
        f"--env=RESTIC_PASSWORD={restic_password}",
    ]
    compose.exec(*restic_args, "backend", "restic", "init")
    compose.exec(*restic_args, "backend", "restic", "backup", "sites")
    compose.exec(*restic_args, "backend", "restic", "snapshots")
    compose.exec(*restic_args, "backend", "restic", "check", "--read-data")


@pytest.fixture(scope="class")
def proxy_frontend(compose: Compose, frappe_site: str, tmp_path_factory, request):
    mode, allowed_ips = request.param
    config = {
        "services": {
            "frontend": {
                "environment": {"TRUST_UPSTREAM_FORWARDED_PROTO": mode},
                "ports": [{"target": 8080, "host_ip": "127.0.0.1"}],
            },
        }
    }
    override = tmp_path_factory.mktemp("proxy") / "proxy-headers.json"
    override.write_text(json.dumps(config))
    try:
        compose(
            "-f",
            str(override),
            "up",
            "-d",
            "--no-deps",
            "--force-recreate",
            "frontend",
        )
        if allowed_ips == "frontend":
            allowed_ips = compose.output(
                "exec", "-T", "frontend", "getent", "ahostsv4", "frontend"
            ).split()[0]
        config["services"]["backend"] = {
            "environment": {"FORWARDED_ALLOW_IPS": allowed_ips}
        }
        override.write_text(json.dumps(config))
        compose("-f", str(override), "up", "-d", "--no-deps", "backend")
        # Refresh Nginx's upstream DNS after backend recreation without changing
        # the frontend address that the explicit allowlist just selected.
        compose("restart", "frontend")
        address = compose.output(
            "-f", str(override), "port", "frontend", "8080"
        ).strip()
        wait_for_frontend(f"http://{address}", frappe_site)
        yield address
    finally:
        compose("up", "-d", "--no-deps", "--force-recreate", "backend", "frontend")


def assert_proxy_headers(address: str, frappe_site: str, https_scheme: str):
    for headers, scheme in (
        ({"X-Forwarded-Proto": "https"}, https_scheme),
        ({"X-Forwarded-Proto": "http"}, "http"),
        ({"X-Forwarded-Proto": "unknown"}, "http"),
        ({}, "http"),
        (
            {
                "X-Forwarded-Proto": "https",
                "X-Forwarded-SSL": "off",
                "X-Forwarded-Protocol": "http",
            },
            https_scheme,
        ),
    ):
        assert_oauth_return_url(f"http://{address}", frappe_site, scheme, headers)


@pytest.mark.parametrize(
    "proxy_frontend", [("off", "*")], indirect=True, ids=["direct"]
)
class TestDirectFrontend:
    def test_proxy_headers(self, proxy_frontend: str, frappe_site: str):
        assert_proxy_headers(proxy_frontend, frappe_site, "http")

    def test_untrusted_wss(self, proxy_frontend: str, frappe_site: str):
        realtime.assert_websocket_rejected(
            proxy_frontend, frappe_site, f"https://{frappe_site}", "wss"
        )


@pytest.mark.parametrize(
    ("proxy_frontend", "https_scheme"),
    [
        (("on", "*"), "https"),
        (("on", "127.0.0.1,::1"), "http"),
        (("on", "frontend"), "https"),
    ],
    indirect=["proxy_frontend"],
    ids=["wildcard", "loopback-only", "explicit-frontend-ip"],
)
def test_proxy_headers(proxy_frontend: str, https_scheme: str, frappe_site: str):
    assert_proxy_headers(proxy_frontend, frappe_site, https_scheme)


def test_invalid_proxy_mode(compose: Compose):
    with pytest.raises(subprocess.CalledProcessError) as invalid:
        compose.output(
            "run",
            "--rm",
            "--no-deps",
            "-T",
            "--entrypoint",
            "nginx-entrypoint.sh",
            "-e",
            "TRUST_UPSTREAM_FORWARDED_PROTO=invalid",
            "frontend",
        )
    assert "must be on or off" in invalid.value.stderr


def test_compose_output_keeps_json_clean(compose: Compose, tmp_path: Path):
    override = tmp_path / "obsolete-version.json"
    # Recent Compose versions warn about this field on stderr.
    override.write_text(json.dumps({"version": "3.8"}))
    services = json.loads(
        compose.output("-f", str(override), "config", "--format", "json")
    )["services"]
    assert "backend" in services


@pytest.mark.parametrize("host_caddy", [False, True], ids=["direct", "host-caddy"])
def test_proxy_configuration(tmp_path: Path, host_caddy: bool, monkeypatch):
    for name in (
        "HTTP_PUBLISH_PORT",
        "TRUST_UPSTREAM_FORWARDED_PROTO",
        "FORWARDED_ALLOW_IPS",
    ):
        monkeypatch.delenv(name, raising=False)
    env_file = tmp_path / ".env"
    settings = Path("example.env").read_text()
    if host_caddy:
        settings += "\nTRUST_UPSTREAM_FORWARDED_PROTO=on\nFORWARDED_ALLOW_IPS=*\nHTTP_PUBLISH_PORT=127.0.0.1:8080\n"
    env_file.write_text(settings)
    compose = Compose(
        project_name="proxy-config-test",
        env_file=str(env_file),
        files=(
            "compose.yaml",
            "overrides/compose.mariadb.yaml",
            "overrides/compose.redis.yaml",
            "overrides/compose.noproxy.yaml",
        ),
    )
    services = json.loads(compose.output("config", "--format", "json"))["services"]
    assert services["frontend"]["environment"]["TRUST_UPSTREAM_FORWARDED_PROTO"] == (
        "on" if host_caddy else "off"
    )
    assert services["backend"]["environment"]["FORWARDED_ALLOW_IPS"] == (
        "*" if host_caddy else "127.0.0.1,::1"
    )
    assert not services["backend"].get("ports")
    if host_caddy:
        ports = services["frontend"]["ports"]
        assert len(ports) == 1
        assert ports[0]["host_ip"] == "127.0.0.1"
        assert ports[0]["published"] == "8080"
        assert ports[0]["target"] == 8080


def test_https(frappe_site: str, compose: Compose):
    compose("-f", "overrides/compose.https.yaml", "up", "-d")
    address = compose.output(
        "-f", "overrides/compose.https.yaml", "port", "proxy", "443"
    ).strip()
    url = f"https://{address}"
    check_url_content(url=url, callback=index_cb, site_name=frappe_site)
    assert_oauth_return_url(url, frappe_site, "https")
    asyncio.run(realtime.check_wss(address, frappe_site))


@pytest.mark.usefixtures("erpnext_setup")
class TestErpnext:
    @pytest.mark.parametrize(
        ("url", "callback"),
        (
            (
                "/api/method/erpnext.templates.pages.search_help.get_help_results_sections?text=help",
                api_cb,
            ),
            ("/assets/erpnext/js/setup_wizard.js", assets_cb),
        ),
    )
    def test_endpoints(
        self, url: str, callback: Any, erpnext_site: str, proxy_address: str
    ):
        check_url_content(
            url=f"http://{proxy_address}{url}",
            callback=callback,
            site_name=erpnext_site,
        )


@pytest.mark.usefixtures("postgres_setup")
class TestPostgres:
    def test_site_creation(self, compose: Compose):
        compose.bench(
            "new-site",
            "test-pg-site.localhost",
            "--db-type",
            "postgres",
            "--admin-password",
            "admin",
        )


def test_arbitrary_uid_execution(compose: Compose):
    """Verify backend and frontend containers start and run under arbitrary UID with GID 0 (OpenShift restricted-v2).

    Executes the entrypoints directly to verify:
    - Container startup with arbitrary non-root UID (1000680000) and GID 0
    - Effective runtime umask (0002)
    - Writability of runtime paths, the bench root, and installed app directories/files
    - Frontend nginx configuration test under arbitrary UID
    """
    check_script = (
        "import os\n"
        "import tempfile\n"
        "uid = os.getuid()\n"
        "gid = os.getgid()\n"
        "assert uid == 1000680000, f'Expected UID 1000680000, got {uid}'\n"
        "assert gid == 0, f'Expected GID 0, got {gid}'\n"
        "with open('/etc/passwd') as f:\n"
        "    frappe_lines = [line for line in f if line.startswith('frappe:')]\n"
        "assert len(frappe_lines) == 1, f'Expected exactly 1 frappe user, found {len(frappe_lines)}'\n"
        "assert not os.access('/etc/passwd', os.W_OK), '/etc/passwd must not be writable'\n"
        "old_umask = os.umask(0)\n"
        "os.umask(old_umask)\n"
        "assert old_umask == 0o002, f'Expected umask 0002, got {oct(old_umask)}'\n"
        "bench_path = '/home/frappe/frappe-bench'\n"
        "for directory in ('/tmp', '/home/frappe', bench_path, f'{bench_path}/sites', f'{bench_path}/flow-server'):\n"
        "    with tempfile.NamedTemporaryFile(dir=directory) as f:\n"
        "        f.write(b'ok')\n"
        "for app in ('frappe', 'erpnext'):\n"
        "    app_path = f'{bench_path}/apps/{app}'\n"
        "    if not os.path.isdir(app_path):\n"
        "        continue\n"
        "    with tempfile.NamedTemporaryFile(dir=app_path) as f:\n"
        "        f.write(b'ok')\n"
        "    with open(f'{app_path}/{app}/__init__.py', 'r+b'):\n"
        "        pass\n"
        "print(f'VERIFIED:{uid}:{gid}')\n"
    )

    compose(
        "run",
        "--rm",
        "--no-deps",
        "--user",
        "1000680000:0",
        "backend",
        "/home/frappe/frappe-bench/env/bin/python",
        "-c",
        check_script,
    )

    compose(
        "run",
        "--rm",
        "--no-deps",
        "--user",
        "1000680000:0",
        "frontend",
        "nginx",
        "-t",
    )
