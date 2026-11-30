import json
import subprocess
import unittest
from unittest.mock import patch

import stable_image_release as release


class StableImageReleaseTests(unittest.TestCase):
    def test_all_published_targets_and_aliases_are_checked(self):
        images = list(release.published_images("15", "v15.128.0", "v15.127.0"))
        self.assertEqual(len(images), 15)
        self.assertIn("docker.io/frappe/erpnext:v15.127.0", images)
        self.assertIn("ghcr.io/frappe/build:v15.128.0", images)
        self.assertIn("ghcr.io/frappe/base:version-15", images)

    def test_frappe_version_and_recipe_changes_invalidate_the_release_key(self):
        with patch.object(
            release.subprocess, "check_output", return_value="recipe-a"
        ) as git:
            key = release.release_key(("15", "v15.128.0", "v15.127.0"), ["3.11"])
            self.assertNotEqual(
                key, release.release_key(("15", "v15.129.0", "v15.127.0"), ["3.11"])
            )
            git.return_value = "recipe-b"
            self.assertNotEqual(
                key, release.release_key(("15", "v15.128.0", "v15.127.0"), ["3.11"])
            )

    def test_only_expected_registry_misses_are_eligible_for_rebuild(self):
        with patch.object(release.subprocess, "run") as inspect:
            manifest = json.dumps({"annotations": {release.ANNOTATION: "expected"}})
            inspect.return_value = subprocess.CompletedProcess([], 0, manifest, "")
            self.assertTrue(release.image_is_current("image", "expected"))
            self.assertFalse(release.image_is_current("image", "other"))
            inspect.return_value = subprocess.CompletedProcess(
                [], 1, "", "image: not found"
            )
            self.assertFalse(release.image_is_current("image", "expected"))
            inspect.return_value = subprocess.CompletedProcess(
                [], 1, "", "429 rate limited"
            )
            with self.assertRaisesRegex(RuntimeError, "429"):
                release.image_is_current("image", "expected")
