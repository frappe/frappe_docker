"""Identify the inputs behind published stable images."""

import argparse
import hashlib
import json
import os
import subprocess

ANNOTATION = "io.frappe_docker.stable-release"
BUILD_INPUTS = (
    ".dockerignore",
    "docker-bake.hcl",
    "images/production",
    "resources/core",
    ".github/workflows/core-publish-images.yml",
)


def release_key(versions, build_args):
    recipe = subprocess.check_output(
        ["git", "ls-tree", "HEAD", "--", *BUILD_INPUTS], text=True
    )
    data = json.dumps([versions, build_args, recipe])
    return hashlib.sha256(data.encode()).hexdigest()


def published_images(major, frappe_version, erpnext_version):
    for registry, targets in (
        ("docker.io/frappe", ("base", "build", "erpnext")),
        ("ghcr.io/frappe", ("base", "build")),
    ):
        for target in targets:
            version = erpnext_version if target == "erpnext" else frappe_version
            for tag in (version, f"v{major}", f"version-{major}"):
                yield f"{registry}/{target}:{tag}"


def image_is_current(image, key):
    result = subprocess.run(
        ["docker", "buildx", "imagetools", "inspect", "--raw", image],
        text=True,
        capture_output=True,
        check=False,
    )
    if result.returncode:
        error = result.stderr.lower().strip()
        if "manifest unknown" in error or error.endswith(": not found"):
            return False
        raise RuntimeError(f"Could not inspect {image}: {result.stderr.strip()}")
    manifest = json.loads(result.stdout)
    return manifest.get("annotations", {}).get(ANNOTATION) == key


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--force-rebuild", action="store_true")
    args = parser.parse_args()
    major = os.environ["RELEASE_LINE"]
    frappe = os.environ["FRAPPE_VERSION"]
    erpnext = os.environ["ERPNEXT_VERSION"]
    key = release_key(
        (major, frappe, erpnext),
        [
            os.environ[name]
            for name in (
                "PYTHON_VERSION",
                "NODE_VERSION",
                "DEBIAN_BASE",
                "INSTALL_WKHTMLTOPDF",
            )
        ],
    )
    publish = args.force_rebuild or not all(
        image_is_current(image, key)
        for image in published_images(major, frappe, erpnext)
    )
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
        print(f"release_key={key}", file=output)
        print(f"publish_needed={str(publish).lower()}", file=output)
    print(f"Stable v{major}: {'build needed' if publish else 'images are current'}")


if __name__ == "__main__":
    main()
