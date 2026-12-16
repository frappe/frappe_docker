"""Exercise the Compose configurator scripts without starting containers."""

import json
import subprocess
import tempfile
import unittest
from pathlib import Path


def compose_services(recipe):
    compose = ["docker", "compose", "--env-file", "example.env"]
    rendered = subprocess.check_output(
        [*compose, "-f", recipe, "config", "--format", "json"]
    )
    return json.loads(rendered)["services"]


class ConfiguratorTests(unittest.TestCase):
    def test_create_site_requires_successful_configuration(self):
        create_site = compose_services("pwd.yml")["create-site"]
        dependency = create_site["depends_on"]["configurator"]
        self.assertEqual(dependency["condition"], "service_completed_successfully")
        self.assertTrue(dependency.get("required", True))

    def test_failed_setting_stops_configuration(self):
        for recipe in ("compose.yaml", "pwd.yml"):
            with self.subTest(recipe=recipe), tempfile.TemporaryDirectory() as work:
                service = compose_services(recipe)["configurator"]
                (Path(work) / "apps").mkdir()
                (Path(work) / "sites").mkdir()

                # Isolate the shell's exit handling from Frappe's value parser.
                stubs = """
node() { return 0; }
bench() {
    echo "$3"
    if [[ "$3" == socketio_port ]]; then return 42; fi
}
"""
                script = service["command"][0].replace("$$", "$")
                result = subprocess.run(
                    [*service["entrypoint"], stubs + script],
                    cwd=work,
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(result.returncode, 42, result.stderr)
                self.assertEqual(result.stdout.splitlines()[-1], "socketio_port")
