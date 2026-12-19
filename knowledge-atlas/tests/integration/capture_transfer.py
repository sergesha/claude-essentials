"""Shared public worker scenario with a deterministic read-only MCP provider."""
import base64
from dataclasses import asdict
import json
import os
from pathlib import Path
import shutil
import sys
import uuid

from knowledge_atlas.contracts import ActionRequest, RuntimeConfig, ServiceContext
from knowledge_atlas.core.git_store import GitStore
from knowledge_atlas.core.publication import Publications
from knowledge_atlas.native_pipeline import execute_native
from knowledge_atlas.operations import inspect_operation, submit
from knowledge_atlas.worker import run_next

TIME = '2026-11-13T00:00:00Z'


def exercise_transfer(tmp_path, session, monkeypatch, *, native):
    provider = tmp_path / 'provider.py'
    page = tmp_path / 'page.json'
    archive = tmp_path / 'transfer.zip'
    provider.write_text("""import json, sys
from pathlib import Path
for line in sys.stdin:
    q = json.loads(line)
    if 'id' not in q: continue
    if q['method'] == 'initialize':
        result = {'protocolVersion': q['params']['protocolVersion'], 'capabilities': {'tools': {}},
                  'serverInfo': {'name': 'fixture', 'version': '1'}}
    elif q['method'] == 'tools/call' and q['params']['name'] == 'list_documents':
        data = Path(sys.argv[1]).read_text()
        assert q['params']['arguments'].get('since') == json.loads(data)['previous_checkpoint']
        result = {'content': [{'type': 'text', 'text': data}]}
    else: raise RuntimeError(q)
    print(json.dumps({'jsonrpc':'2.0', 'id':q['id'], 'result':result}), flush=True)
""")
    route = {'connector_kind': 'custom-mcp', 'configured_route_ref': 'docs', 'revision_order': 'integer',
             'checkpoint_argument': 'since',
             'connector_config': {'enabled': True, 'mode': 'mcp-stdio', 'transport': {
                 'type': 'stdio', 'command': sys.executable, 'args': [str(provider), str(page)]},
                 'readOnlyOperations': [{'type': 'tool', 'name': 'list_documents', 'args': {}}]}}

    def operation(verb, payload, *, fail=False):
        request = ActionRequest(verb, atlas_id=identity if verb not in ('atlas.create', 'archive.restore') else None,
                                expected_publication=ready if verb not in ('atlas.create', 'archive.restore') else None,
                                request_id=str(uuid.uuid4()), payload=payload)
        queued = submit(service, request)
        run_next(service)
        record = inspect_operation(service, queued.operation_id)
        if fail:
            assert record.state == 'failed' and record.error['code'] == fail, record
        else:
            assert record.state == 'succeeded', (record, (record.evidence/'traceback.txt').read_text())
        return record.result

    def capture(revision, identities, *, fail=False):
        events = [{'item_id': 'item', 'logical_source_id': logical, 'operation': 'upsert', 'revision': revision,
                   'locator': {'id': 'item'}, 'name': 'doc.txt', 'media_type': 'text/plain',
                   'original_b64': base64.b64encode(f'The {logical} trial used method {revision}.'.encode()).decode()}
                  for logical in identities]
        page.write_text(json.dumps({'complete': True, 'previous_checkpoint': '1' if ready else None,
                                    'next_checkpoint': revision, 'events': events}))
        return operation('sources.submit', {'captures': [{'route_id': 'provider'}], 'recorded_at': TIME}, fail='capture_unresolved' if fail else False)

    def in_process_source(context):
        # Run the real request/binding/adapter and candidate pipeline with a
        # local author fixture. No model-provider credentials are required.
        return execute_native({'request': asdict(context.request), 'configuration': context.configuration,
            'runtime_root': str(runtime), 'atlas_path': str(context.atlas_path), 'evidence': str(context.evidence),
            'service_root': str(service.service_root), 'vector_cache': str(service.service_root/'vectors'),
            'operation_id': context.operation_id})

    if not native:
        from knowledge_atlas.core import connector_capture
        def envelope(*args):
            return json.dumps({'operations': [{'name': 'list_documents', 'result': {
                'structuredContent': json.loads(page.read_text())}}]}).encode()
        monkeypatch.setattr(connector_capture, '_native', envelope)

    ready = identity = None
    for stage in ('original', 'restored'):
        directory = tmp_path / stage
        directory.mkdir()
        with session(directory) as graph:
            runtime = graph['runtime']
            monkeypatch.setenv('KNOWLEDGE_ATLAS_OPENWIKI_ROOT', str(runtime / 'openwiki'))
            if native:
                monkeypatch.setenv('PATH', str(runtime/'native-tools/node/bin') + os.pathsep + os.environ['PATH'])
                monkeypatch.setenv('POC9_EXTRACT_BIN', str(runtime/'extract/target/debug/poc9-extract'))
            service = ServiceContext(directory/'service', RuntimeConfig(runtime) if native else None,
                configuration={'connector_routes': {'provider': route}, 'graph': {'url': graph['graph'].url}},
                handlers={'sources.submit': in_process_source})
            store = GitStore(directory/'project')
            if stage == 'original':
                identity = operation('atlas.create', {'path': str(store.base)}).data['atlas_id']
                if not native:
                    shutil.copytree(graph['assets'], store.base/'assets')
                # Alias collision must abort before either provider sees a request.
                service.configuration['connector_routes']['alias'] = route
                operation('sources.submit', {'captures': [{'route_id': 'provider'}, {'route_id': 'alias'}],
                                              'recorded_at': TIME}, fail='invalid_request')
                assert not list(service.service_root.rglob('capture-input.json'))
                del service.configuration['connector_routes']['alias']
                initial = capture('1', ['shared'])
                result = operation('candidate.decide', {'candidate': initial.data['candidate'], 'action': 'accept',
                    'actor': 'Fixture', 'kind': 'synthetic', 'reason': 'Qualify capture transfer', 'decided_at': TIME})
                ready = result.publication
                assert ready, result.data
                content = result.data['accepted_content']
                capture('2', ['other', 'shared'], fail=True)
            else:
                restored = operation('archive.restore', {'archive': str(archive), 'path': str(store.base)})
                assert restored.publication == ready and restored.data['atlas_id'] == identity
            capture('2', ['shared'], fail=True)
            assert Publications(store).ready() == ready
            assert Publications(store).read(ready)['content_commit'] == content
            assert store.read(content)['source_capture']['checkpoints'] == {'provider': '1'}
            if stage == 'original':
                operation('archive.export', {'path': str(archive)})
            else:
                corrected = capture('3', ['shared'])
                assert store.read(corrected.data['candidate'])['source_capture']['checkpoints'] == {'provider': '3'}
                assert Publications(store).ready() == ready
        if stage == 'original':
            shutil.rmtree(store.base)
            shutil.rmtree(service.service_root)
