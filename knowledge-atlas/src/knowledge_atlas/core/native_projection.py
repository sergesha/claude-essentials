"""Materialize accepted Git content in one native database, retaining old commits."""
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import hashlib
import json
import math
from pathlib import Path
import sqlite3
import tempfile
import time
from .git_store import git
from .index_progress import wait_for_index
from .projection_checkpoint import ProjectionCheckpoint
from .graph_stage import records_for, record_schema
from .vector_projection import chunk_schema
from .vector_chunks import chunks_for
from .embedding_provider import initialize_cache, verified_vectors, raw_vectors
from .serving import chunk_manifest, source_metadata


def canonical_record(record):
    result = dict(record)
    result['@id'] = result['@id'].split('/data/')[-1]
    result['links'] = sorted(v.split('/data/')[-1] for v in result.get('links', []))
    for field in ('subject', 'object'):
        if field in result:
            result[field] = result[field].split('/data/')[-1]
    for field in ('recorded_at', 'accepted_at', 'normalized_instant'):
        if field in result:
            instant = datetime.fromisoformat(result[field].replace('Z', '+00:00'))
            # TerminusDB serializes offset-aware xsd:dateTime values in UTC.
            if instant.tzinfo is not None:
                instant = instant.astimezone(timezone.utc)
            result[field] = instant.isoformat()
    if 'normalized_number' in result:
        # TerminusDB may serialize xsd:decimal as a JSON number. Compare its
        # canonical decimal representation to the exact retained lexeme.
        try:
            number=Decimal(str(result['normalized_number']))
            if not number.is_finite() or abs(number.adjusted())>200 or len(number.as_tuple().digits)>200:raise ValueError('unsupported normalized graph scalar precision')
            value=format(number,'f')
            if '.' in value:value=value.rstrip('0').rstrip('.')
            result['normalized_number']='0' if value in ('-0','+0') else value
        except (InvalidOperation,TypeError) as error:
            raise ValueError('invalid normalized graph scalar') from error
    return result


class NativeProjection:
    def __init__(self, store, graph, tokenizer, formatter, cache):
        self.store, self.graph = store, graph
        self.index_idle_seconds = 300
        self.index_event = None
        self.operation_root = None
        self.resuming = False
        self.tokenizer, self.formatter, self.cache = tokenizer, formatter, Path(cache)

    def build(self, content, *, knowledge_only=True):
        started = time.monotonic()
        snapshot = self.store.read(content)
        if snapshot['manifest']['status'] != 'accepted':
            raise ValueError('accepted Git content required')
        profile = json.loads(git(self.store.root, 'show', content + ':embedding-profile.json'))
        g = self.graph
        checkpoint = None
        if self.operation_root is not None:
            manifest = snapshot['manifest']
            checkpoint = ProjectionCheckpoint(self.operation_root, dict(
                content=content, atlas=manifest.get('package_id'), endpoint=g.url,
                database=g.database, profile=profile['profile_id'],
                base=manifest.get('acceptance', {}).get('base_publication')), resuming=self.resuming,
                projection_scope='knowledge' if knowledge_only else 'with_sources')
            knowledge_only = checkpoint.projection_scope == 'knowledge'
        records = records_for(snapshot, content)
        if knowledge_only:
            records = [source_metadata(record) if record['kind'] == 'source' else record for record in records]
        searchable = [record for record in records if not knowledge_only or record['kind'] != 'source']
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'profile.json'
            path.write_text(json.dumps(profile))
            chunks = chunks_for(searchable, path, self.tokenizer, self.formatter)
        initialize_cache(self.cache)
        resume = checkpoint is not None and checkpoint.target is not None
        index_path = '/api/index/' + g.database
        if resume:
            commit = checkpoint.target
            self._verify_graph(commit, records, chunks)
        else:
            commit = self._materialize(records, chunks, checkpoint)
        materialized = time.monotonic()

        def dispatch():
            if checkpoint:
                checkpoint.save('dispatching')
            g.call('POST', index_path, {})
            if checkpoint:
                checkpoint.save('waiting')

        def resume_dispatch(status):
            if not isinstance(status, dict):
                raise ValueError('cannot confirm index state')
            current = (status.get('branch_processing') or {}).get('current_commit')
            if current == commit:
                return
            if current or status.get('branch_head_commit') != commit or status.get('status') != 'not_found':
                raise ValueError('unverified index dispatch state')
            dispatch()

        if not resume:
            dispatch()
        # A lost acknowledgement must never cause a second index request.
        pending = resume and checkpoint.phase == 'materialized'
        wait_for_index(lambda: g.call('GET', index_path)['body'],
                       commit, idle_seconds=self.index_idle_seconds,
                       maximum=checkpoint.maximum if checkpoint else None,
                       save=checkpoint.advance if checkpoint else None,
                       emit=self.index_event, clock=time,
                       on_first_status=resume_dispatch if pending else None)
        indexed = time.monotonic()
        self._verify_graph(commit, records, chunks)
        export = g.call('GET', '/api/plugin/search-embeddings/' + g.database + '/local/commit/' + commit + '?compress_ids=false')['body']
        if export.get('served_commit') != commit:
            raise ValueError('export served commit mismatch')
        vectors = export['doc_embeddings']
        expected_ids = {'terminusdb:///data/Chunk/' + d['key'] for d in chunks}
        if not expected_ids.issubset(vectors):
            raise ValueError('native vectors missing for current graph chunks')
        # Native changed-text updates can retain deleted chunk rows. Canonical
        # membership is the exact graph, also used BEFORE ranking by the reader.
        # Retain this limitation explicitly; do not relabel native export as exact.
        excluded_ids = sorted(set(vectors) - expected_ids)
        with sqlite3.connect(self.cache / 'vectors.sqlite3') as db:
            cached = [artifact for _, artifact in verified_vectors(db)]
        artifacts = {};max_error = 0.0
        for d in chunks:
            final_input = 'title: none | text: ' + d['text']
            artifact = next((a for a in cached if a['profile_id'] == profile['profile_id']
                             and a['role'] == 'document' and a['input'] == final_input), None)
            if artifact is None:
                raise ValueError('portable vector artifact missing')
            raw = raw_vectors([artifact['raw768']], 1)[0][:256]
            expected_norm = math.sqrt(sum(x*x for x in raw))
            vector = vectors['terminusdb:///data/Chunk/' + d['key']]
            if len(vector) != 256 or not all(math.isfinite(x) for x in vector):
                raise ValueError('native vector shape mismatch')
            error = max(abs(x/expected_norm-y) for x,y in zip(raw, vector))
            if error > 1e-6:
                raise ValueError('native vector differs from profile artifact')
            max_error = max(max_error, error)
            artifacts[hashlib.sha256(final_input.encode()).hexdigest()] = artifact
        return {'content_commit': content, 'database': g.database, 'graph_commit': commit,
                'search_checkpoint': commit, 'ready': True, 'profile_id': profile['profile_id'],
                'record_count': len(records), 'chunk_count': len(chunks),
                'vector_artifacts': artifacts, 'vector_max_error': max_error,
                'native_export_excluded_ids': excluded_ids,
                **({'projection_scope': 'knowledge', 'serving_chunks': chunk_manifest(chunks)}
                   if knowledge_only else {}),
                'vector_export_scope': 'exact graph chunk membership',
                'timing': {'materialize_seconds': materialized-started, 'index_seconds': indexed-materialized,
                           'verify_seconds': time.monotonic()-indexed}, 'update_mode': 'same-database-full-document-replacement'}

    def _materialize(self, records, chunks, checkpoint):
        g = self.graph
        try:
            g.call('GET', '/api/document/' + g.database + '?graph_type=schema&as_list=true')
        except RuntimeError:
            if not g.trace or g.trace[-1]['status'] != 404:
                raise
            g.call('POST', '/api/db/' + g.database, {'label': 'PoC9 reviewed atlas projections', 'schema': True})
            g.call('POST', '/api/document/' + g.database + '?graph_type=schema&author=poc9&message=schema',
                   [record_schema(embed=False), chunk_schema()])
        # Full document replacement in the SAME versioned database; this is a
        # bounded baseline, not a claim of optimal incremental update cost.
        if checkpoint:
            checkpoint.save('replacing')
        result = g.call('POST', '/api/document/' + g.database + '?full_replace=true&author=poc9&message=reviewed-content', records + chunks)
        commit = result['headers']['terminusdb-data-version'].split(':')[-1]
        if checkpoint:
            checkpoint.target = commit
            checkpoint.save('materialized')
        return commit

    def _verify_graph(self, commit, records, chunks):
        g = self.graph
        actual = g.documents(commit)
        actual_records = {d['key']: canonical_record(d) for d in actual if d['@type'] == 'Record'}
        if actual_records != {d['key']: canonical_record(d) for d in records}:
            raise ValueError('graph records do not match reviewed Git content')
        actual_chunks = {d['key']: d for d in actual if d['@type'] == 'Chunk'}
        if set(actual_chunks) != {d['key'] for d in chunks}:
            raise ValueError('graph chunk membership mismatch')
        for d in chunks:
            saved = actual_chunks[d['key']]
            if any(saved.get(k) != v for k,v in d.items() if k != 'record') or saved['record'].split('/data/')[-1] != d['record']:
                raise ValueError('graph chunk contents mismatch')
