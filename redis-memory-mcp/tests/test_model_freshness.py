import importlib.util
from pathlib import Path
from runpy import run_path
from unittest.mock import patch
from urllib.parse import parse_qs

import pytest


script = Path(__file__).resolve().parents[1] / 'scripts/check_model_freshness.py'
spec = importlib.util.spec_from_file_location('check_model_freshness', script)
freshness = importlib.util.module_from_spec(spec)
spec.loader.exec_module(freshness)

LATEST = 'a' * 40


def upstream_files():
    return [{'path': path, 'lfs': {'oid': digest}}
            for path, digest in freshness.MODEL_FILE_SHA256.items()]


def test_new_revision_can_reuse_identical_model_artifacts():
    with patch.object(freshness, 'model_metadata', side_effect=[{'sha': LATEST}, upstream_files()]) as metadata:
        assert freshness.verify_latest() == LATEST

    read_revision, read_files = metadata.call_args_list
    assert read_revision.args == ('revision/main',)
    route, form = read_files.args
    assert route == f'paths-info/{LATEST}'
    assert parse_qs(form.decode('ascii')) == {'paths': list(freshness.MODEL_FILE_SHA256)}


@pytest.mark.parametrize('path', list(freshness.MODEL_FILE_SHA256))
def test_any_changed_model_artifact_blocks_publication(path):
    files = upstream_files()
    next(item for item in files if item['path'] == path)['lfs']['oid'] = 'b' * 64
    with patch.object(freshness, 'model_metadata', side_effect=[{'sha': LATEST}, files]):
        with pytest.raises(ValueError, match='updated Q4 artifacts') as error:
            freshness.verify_latest()
    assert path in str(error.value)


def test_missing_checksum_blocks_publication():
    with patch.object(freshness, 'model_metadata', side_effect=[{'sha': LATEST}, upstream_files()[:-1]]):
        with pytest.raises(ValueError, match='Cannot verify the upstream SHA-256'):
            freshness.verify_latest()


def test_prepare_records_a_new_revision_and_all_checksums(tmp_path):
    lock = tmp_path / 'embedding_model.py'
    lock.write_bytes(freshness.MODEL_LOCK.read_bytes())
    files = upstream_files()
    files[-1]['lfs']['oid'] = 'b' * 64

    with patch.object(freshness, 'model_metadata', side_effect=[{'sha': LATEST}, files]):
        assert freshness.prepare_release(lock) == (LATEST, True)

    prepared = run_path(str(lock))
    assert prepared['MODEL'] == freshness.MODEL
    assert prepared['REVISION'] == LATEST
    assert prepared['MODEL_FILE_SHA256'] == {item['path']: item['lfs']['oid'] for item in files}


def test_prepare_keeps_the_profile_for_a_metadata_only_change(tmp_path):
    lock = tmp_path / 'embedding_model.py'
    original = freshness.MODEL_LOCK.read_bytes()
    lock.write_bytes(original)

    with patch.object(freshness, 'model_metadata', side_effect=[{'sha': LATEST}, upstream_files()]):
        assert freshness.prepare_release(lock) == (freshness.REVISION, False)

    assert lock.read_bytes() == original
