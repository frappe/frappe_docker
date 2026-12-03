import unittest

from publish_images import check_image_index


class ImageIndexTests(unittest.TestCase):
    def setUp(self):
        self.images = [
            {
                "digest": f"sha256:{arch}",
                "platform": {"os": "linux", "architecture": arch},
            }
            for arch in ("amd64", "arm64")
        ]
        self.attestations = [
            {
                "platform": {"os": "unknown", "architecture": "unknown"},
                "annotations": {
                    "vnd.docker.reference.type": "attestation-manifest",
                    "vnd.docker.reference.digest": image["digest"],
                },
            }
            for image in self.images
        ]

    def test_accepts_an_attested_image_for_each_platform(self):
        check_image_index(
            {"manifests": self.images + self.attestations}, "frappe/erpnext"
        )

    def test_rejects_missing_or_duplicate_platforms(self):
        for images in (self.images[:1], self.images + self.images[:1]):
            with self.subTest(images=images), self.assertRaisesRegex(
                ValueError, "one image for each release platform"
            ):
                check_image_index(
                    {"manifests": images + self.attestations}, "frappe/erpnext"
                )

    def test_rejects_a_platform_without_attestations(self):
        with self.assertRaisesRegex(ValueError, "missing attestations"):
            check_image_index(
                {"manifests": self.images + self.attestations[:1]}, "frappe/erpnext"
            )
