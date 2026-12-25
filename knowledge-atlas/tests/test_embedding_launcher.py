"""Runtime launch must not consume an unused atlas/restore destination."""
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
import urllib.request


def test_bridge_start_preserves_unused_atlas_destination(tmp_path):
    package=Path(__file__).resolve().parents[1]
    with socket.socket() as sock:
        sock.bind(('127.0.0.1',0)); port=sock.getsockname()[1]
    destination=tmp_path/'unused-atlas'
    process=subprocess.Popen([sys.executable,str(package/'runtime/embedding-provider.py'),
        '--profile',str(package/'runtime/embedding-profile.json'),'--cache',str(destination/'vectors'),
        '--endpoint','http://127.0.0.1:1','--port',str(port)],
        env={**os.environ,'PYTHONPATH':str(package/'src')},stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    try:
        deadline=time.monotonic()+10
        while True:
            assert process.poll() is None
            try:
                with urllib.request.urlopen(f'http://127.0.0.1:{port}/stats',timeout=1) as response:
                    assert json.load(response)['inference_calls']==0
                break
            except OSError:
                assert time.monotonic()<deadline
                time.sleep(.05)
        with urllib.request.urlopen(f'http://127.0.0.1:{port}/v1/models',timeout=1) as response:
            assert json.load(response)['data'][0]['id'].startswith('poc9-gemma-q4-')
        assert not destination.exists(), 'launch/readiness must leave create/restore destination unused'
    finally:
        process.terminate();process.wait(timeout=10)


def test_gemma_disables_telemetry_before_onnx_import(monkeypatch):
    import runpy
    import pytest

    # Stop at the import boundary so the test needs neither weights nor ONNX.
    monkeypatch.setenv('ORT_DISABLE_TELEMETRY', '0')
    monkeypatch.setitem(sys.modules, 'numpy', object())
    monkeypatch.setitem(sys.modules, 'tokenizers', type('Module', (), {'Tokenizer': object}))
    monkeypatch.setitem(sys.modules, 'onnxruntime', None)
    service = runpy.run_path(str(Path(__file__).resolve().parents[1] / 'runtime/gemma-service.py'))
    with pytest.raises(ModuleNotFoundError, match='onnxruntime'):
        service['Runtime']()
    assert os.environ.get('ORT_DISABLE_TELEMETRY') == '1'


def test_bridge_batches_only_missing_inputs_in_order(tmp_path, monkeypatch):
    from knowledge_atlas.core.embedding_provider import EmbeddingProvider

    profile = Path(__file__).resolve().parents[1] / 'runtime/embedding-profile.json'
    bridge = EmbeddingProvider(profile, tmp_path / 'vectors', 'offline')
    batches = []

    def request(path, body=None):
        if path == '/info':
            return bridge.profile['profile']['endpoint']
        assert path == '/embed' and body['truncate'] is False
        inputs = body['inputs']
        assert 1 <= len(inputs) <= 4
        batches.append(len(inputs))
        return [[float(text.split()[-1])] * 768 for text in inputs]

    monkeypatch.setattr(bridge, 'request', request)
    body = dict(model=bridge.profile['model_namespace'], dimensions=256, role='document')
    bridge.embed(dict(body, input=['item 2']))
    ids = [1, 2, 3, 4, 5, 1, 6]
    result = bridge.embed(dict(body, input=[f'item {i}' for i in ids]))
    assert [row['embedding'][0] for row in result['data']] == ids
    assert batches == [1, 4, 1]
    assert bridge.stats['inference_calls'] == 3
