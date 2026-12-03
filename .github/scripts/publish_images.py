import json
import os
import re
import subprocess
import sys
from pathlib import Path

ARCHITECTURES = ("amd64", "arm64")


def publish_images(metadata_dir):
    build_metadata = {
        arch: json.loads((metadata_dir / f"{arch}.json").read_text())
        for arch in ARCHITECTURES
    }

    publish_commands = []
    for namespace, group in (
        (os.environ["DOCKER_HUB_NAMESPACE"], "default"),
        (os.environ["GHCR_NAMESPACE"], "base-images"),
    ):
        plan = json.loads(
            subprocess.check_output(
                ["docker", "buildx", "bake", "-f", "docker-bake.hcl", "--print", group],
                env={**os.environ, "REGISTRY_USER": namespace},
            )
        )
        for target, config in plan["target"].items():
            tags = list(dict.fromkeys(filter(None, config["tags"])))
            repository = tags[0].rsplit(":", 1)[0]
            sources = []
            for arch, metadata in build_metadata.items():
                digest = metadata[target]["containerimage.digest"]
                if not re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
                    raise ValueError(f"{target} ({arch}) has an invalid image digest")
                sources.append(f"{repository}@{digest}")

            command = ["docker", "buildx", "imagetools", "create"]
            index = json.loads(
                subprocess.check_output([*command, "--dry-run", *sources])
            )
            check_image_index(index, repository)
            for tag in tags:
                command.extend(["--tag", tag])
            publish_commands.append([*command, *sources])

    # Validate all image indexes before updating any release tags.
    for command in publish_commands:
        subprocess.run(command, check=True)


def check_image_index(index, repository):
    images = [
        manifest
        for manifest in index["manifests"]
        if manifest.get("platform", {}).get("os") == "linux"
    ]
    architectures = sorted(image["platform"]["architecture"] for image in images)
    if architectures != list(ARCHITECTURES):
        raise ValueError(
            f"{repository} must contain one image for each release platform"
        )

    annotations = (manifest.get("annotations", {}) for manifest in index["manifests"])
    attested_digests = {
        entry.get("vnd.docker.reference.digest")
        for entry in annotations
        if entry.get("vnd.docker.reference.type") == "attestation-manifest"
    }
    if any(image["digest"] not in attested_digests for image in images):
        raise ValueError(f"{repository} is missing attestations for a release platform")


if __name__ == "__main__":
    publish_images(Path(sys.argv[1]))
