"""Publish an Atlas version index from two already-qualified platform receipts."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess

REGISTRY = "ghcr.io/sergesha/knowledge-atlas"
ARCHITECTURES = ("amd64", "arm64")
DIGEST = re.compile(r"sha256:[a-f0-9]{64}")


def manifest(reference):
    result = subprocess.run(
        ["docker", "buildx", "imagetools", "inspect", reference, "--raw"],
        capture_output=True,
    )
    if result.returncode:
        # Only an explicit registry absence permits creating a new tag.
        if result.stderr.decode().strip() == f"ERROR: {reference}: not found":
            return None
        raise subprocess.CalledProcessError(
            result.returncode, result.args, result.stdout, result.stderr,
        )
    return json.loads(result.stdout), "sha256:" + hashlib.sha256(result.stdout).hexdigest()


def read_children(receipts, version, revision):
    children = {}
    for path in sorted(receipts.glob("atlas-publication-*/publication.json")):
        evidence = json.loads(path.read_text())
        if evidence.get("version") != version or evidence.get("revision") != revision:
            raise ValueError(f"{path}: wrong release identity")
        if evidence.get("tag") != f"knowledge-atlas-v{version}":
            raise ValueError(f"{path}: wrong release tag")
        platform = evidence.get("platform")
        if platform not in {f"linux/{arch}" for arch in ARCHITECTURES}:
            raise ValueError(f"{path}: unsupported image platform")
        arch = platform.removeprefix("linux/")
        identity = {key: evidence.get(key) for key in ("digest", "config_id")}
        if any(not isinstance(value, str) or not DIGEST.fullmatch(value) for value in identity.values()):
            raise ValueError(f"{path}: invalid platform digest or config ID")
        if children.setdefault(arch, identity) != identity:
            raise ValueError(f"{path}: conflicting receipts for {platform}")
    if set(children) != set(ARCHITECTURES):
        raise ValueError("Both platform publication receipts are required")
    return children


def publish(receipts, version, revision, output):
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version) or not re.fullmatch(r"[0-9a-f]{40}", revision):
        raise ValueError("Expected the coordinated version and exact source revision")
    children = read_children(receipts, version, revision)
    for arch, identity in children.items():
        child = manifest(f"{REGISTRY}:{version}-{arch}")
        if (child is None or child[1] != identity["digest"]
                or child[0].get("config", {}).get("digest") != identity["config_id"]):
            raise ValueError(f"Registry child identity does not match the {arch} receipt")

    tag = f"{REGISTRY}:{version}"
    index = manifest(tag)
    if index is None:
        subprocess.run(
            ["docker", "buildx", "imagetools", "create", "--tag", tag,
             *(f"{REGISTRY}@{children[arch]['digest']}" for arch in ARCHITECTURES)],
            check=True,
        )
        index = manifest(tag)
    if index is None:
        raise ValueError("The version index is missing")
    document, digest = index
    entries = document.get("manifests", [])
    published = {
        (entry["platform"]["os"], entry["platform"]["architecture"]): entry["digest"]
        for entry in entries
    }
    expected = {("linux", arch): child["digest"] for arch, child in children.items()}
    if len(entries) != len(expected) or published != expected:
        raise ValueError("The version tag does not match the two qualified platform manifests")
    output.write_text(json.dumps({
        "version": version, "revision": revision, "digest": digest, "platforms": children,
    }, indent=2) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--receipts", type=Path, required=True)
    parser.add_argument("--version", required=True)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    publish(args.receipts, args.version, args.revision, args.output)


if __name__ == "__main__":
    main()
