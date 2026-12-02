#!/usr/bin/env python3
"""Verify that the pinned EmbeddingGemma Q4 files match the upstream release."""
import json
from pathlib import Path
import re
import sys
from urllib.parse import urlencode
from urllib.request import urlopen

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'server'))
from embedding import MODEL, MODEL_FILE_SHA256, REVISION


def model_metadata(route, data=None):
    with urlopen(f'https://huggingface.co/api/models/{MODEL}/{route}', data=data, timeout=20) as response:
        return json.load(response)


def verify_latest():
    latest = model_metadata('revision/main').get('sha')
    if not isinstance(latest, str) or not re.fullmatch(r'[0-9a-f]{40}', latest):
        raise ValueError(f'Cannot verify the latest revision of {MODEL}')

    form = urlencode({'paths': list(MODEL_FILE_SHA256)}, doseq=True).encode('ascii')
    files = {item['path']: item for item in model_metadata(f'paths-info/{latest}', form)}
    for path, digest in MODEL_FILE_SHA256.items():
        upstream = (files.get(path, {}).get('lfs') or {}).get('oid')
        if not isinstance(upstream, str) or not re.fullmatch(r'[0-9a-f]{64}', upstream):
            raise ValueError(f'Cannot verify the upstream SHA-256 for {path} at {latest}')
        if upstream != digest:
            raise ValueError(
                f'{MODEL} has updated Q4 artifacts at {latest} ({path}). '
                f'The release pins {REVISION}. Qualify the new files, update the pinned checksums '
                'and validate the embedding profile migration before publishing.'
            )
    return latest


if __name__ == '__main__':
    try:
        latest = verify_latest()
    except (OSError, ValueError) as error:
        sys.exit(f'EmbeddingGemma Q4 freshness check failed: {error}')
    print(f'Pinned EmbeddingGemma Q4 files match {MODEL}@{latest}.')
