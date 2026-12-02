#!/usr/bin/env python3
"""Prepare or verify the pinned EmbeddingGemma Q4 release files."""
import argparse
import json
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory
from urllib.parse import urlencode
from urllib.request import urlopen

MODEL_LOCK = Path(__file__).resolve().parents[1] / 'server' / 'embedding_model.py'
sys.path.insert(0, str(MODEL_LOCK.parent))
from embedding_model import MODEL, MODEL_FILE_SHA256, REVISION


def model_metadata(route, data=None):
    with urlopen(f'https://huggingface.co/api/models/{MODEL}/{route}', data=data, timeout=20) as response:
        return json.load(response)


def latest_model_files():
    metadata = model_metadata('revision/main')
    latest = metadata.get('sha') if isinstance(metadata, dict) else None
    if not isinstance(latest, str) or not re.fullmatch(r'[0-9a-f]{40}', latest):
        raise ValueError(f'Cannot verify the latest revision of {MODEL}')

    form = urlencode({'paths': list(MODEL_FILE_SHA256)}, doseq=True).encode('ascii')
    files = {item['path']: item for item in model_metadata(f'paths-info/{latest}', form)}
    checksums = {}
    for path in MODEL_FILE_SHA256:
        upstream = (files.get(path, {}).get('lfs') or {}).get('oid')
        if not isinstance(upstream, str) or not re.fullmatch(r'[0-9a-f]{64}', upstream):
            raise ValueError(f'Cannot verify the upstream SHA-256 for {path} at {latest}')
        checksums[path] = upstream
    return latest, checksums


def verify_latest():
    latest, checksums = latest_model_files()
    changed = [path for path, digest in MODEL_FILE_SHA256.items() if checksums[path] != digest]
    if changed:
        raise ValueError(
            f'{MODEL} has updated Q4 artifacts at {latest} ({", ".join(changed)}). '
            f'The release pins {REVISION}. Run this script with --prepare, qualify the new files '
            'and validate the embedding profile migration before publishing.'
        )
    return latest


def prepare_release(lock_path):
    latest, checksums = latest_model_files()
    if checksums == MODEL_FILE_SHA256:
        return REVISION, False

    fields = ''.join(f'    {path!r}: {digest!r},\n' for path, digest in checksums.items())
    contents = (
        '"""EmbeddingGemma Q4 files selected for this release."""\n\n'
        f'MODEL = {MODEL!r}\n'
        f'REVISION = {latest!r}\n'
        f'MODEL_FILE_SHA256 = {{\n{fields}}}\n'
    )
    with TemporaryDirectory(dir=lock_path.parent) as directory:
        candidate = Path(directory) / lock_path.name
        candidate.write_text(contents, encoding='utf-8')
        candidate.replace(lock_path)
    return latest, True


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--prepare', action='store_true', help='update the candidate lock if upstream Q4 files changed')
    args = parser.parse_args()
    try:
        if args.prepare:
            revision, changed = prepare_release(MODEL_LOCK)
            if changed:
                print(f'Prepared {MODEL}@{revision}. Qualify the candidate and verify the profile migration.')
            else:
                print(f'Pinned {MODEL}@{revision} already uses the latest Q4 files.')
        else:
            latest = verify_latest()
            print(f'Pinned EmbeddingGemma Q4 files match {MODEL}@{latest}.')
    except (OSError, ValueError) as error:
        sys.exit(f'EmbeddingGemma Q4 freshness check failed: {error}')
