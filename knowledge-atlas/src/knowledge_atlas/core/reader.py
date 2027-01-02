"""Pinned published reads with explicit current per-record synthetic permissions.

The policy callback is evaluated on each operation, including historical reads.
This adapter is not production authentication. Retrieval does not by itself
establish that a statement is applicable to the caller's case.
"""
import json
from ..contracts import AtlasError
from .applicability import assess, instant
from .graph_stage import GraphStage, records_for, short_id
from .publication import Publications, acceptance_instant
from .serving import projection_override


def projection_receipt(store, publication, receipt):
    """Apply a verified local rebuild to the selected Git publication."""
    rebuilt = projection_override(store, publication)
    if rebuilt is None:
        return dict(receipt)
    if (not isinstance(rebuilt, dict) or rebuilt.get('content_commit') != receipt['content_commit']
            or rebuilt.get('profile_id') != receipt['profile_id']
            or rebuilt.get('projection_scope') != 'knowledge'
            or rebuilt.get('ready') is not True or not rebuilt.get('graph_commit')
            or rebuilt.get('search_checkpoint') != rebuilt['graph_commit']):
        raise ValueError('rebuilt projection does not match published content')
    return {**receipt, **{field: rebuilt[field] for field in ('database', 'graph_commit', 'search_checkpoint')}}


class AtlasReader:
    def __init__(self, store, url, policy, publication=None, *, as_known_at=None, verify_database=None,
                 ordinary=True):
        if publication is not None and as_known_at is not None:
            raise ValueError('choose publication or as_known_at, not both')
        self.store, self.pubs, self.policy = store, Publications(store), policy
        self.chain = {}
        self.states = {}
        if ordinary and as_known_at is None:
            self.publication = publication if publication is not None else self.pubs.ready()
            if not self.publication:
                raise ValueError('no published slice')
        else:
            self.publication = self._select_from_history(publication, as_known_at)
        self.serving = self.pubs.serving_state(self.publication)
        self.states[self.publication] = self.serving
        receipt = self.serving['receipt']
        self.chain.setdefault(self.publication, receipt)
        self.records = self.serving['records']
        self.recorded_at = self.serving['recorded_at']
        self._open_graph(url, receipt, verify_database)

    def _select_from_history(self, publication, as_known_at):
        ready = self.pubs.ready()
        current = ready
        if not current:
            raise ValueError('no published slice')
        while current:
            if current in self.chain:
                raise ValueError('publication history cycle')
            receipt = self.pubs.read(current)
            self.chain[current] = receipt
            current = receipt['previous_publication']
        if as_known_at is not None:
            when = instant(as_known_at)
            for oid, receipt in self.chain.items():
                if acceptance_instant(receipt) <= when:
                    return oid
            raise ValueError('no published slice accepted by requested time')
        selected = publication if publication is not None else ready
        if selected not in self.chain:
            raise ValueError('slice is not in published history')
        return selected

    def _open_graph(self, url, receipt, verify_database):
        self.receipt = projection_receipt(self.store, self.publication, receipt)
        database_name = self.receipt['database']
        if verify_database is not None:
            verify_database(database_name)
        self.graph = GraphStage(url, database_name)

    def matching_decision_receipt(self, publication=None):
        self._state(publication or self.publication)
        return True

    def _state(self, publication):
        if publication not in self.chain:
            raise ValueError('slice is not in pinned published history')
        if publication not in self.states:
            self.states[publication] = self.pubs.serving_state(publication)
        return self.states[publication]

    def _visible(self, records, candidates=None, *, grounds=None):
        if grounds is None:
            grounds = self.serving.get('grounds', ())
        historical = {(row['package'], row['commit']): row['records'] for row in grounds}
        allowed = set(self.policy())
        # A node is scoped to its exact document set, including pinned package
        # provenance. Traverse dependencies once, then propagate denial backwards.
        # This keeps valid cycles visible without caching an optimistic cycle
        # result that could conceal a denied descendant.
        roots = {(id(records), rid) for rid in allowed.intersection(records if candidates is None else candidates)
                 if rid in records}
        pending = [(rid, records) for _, rid in roots]
        visited, denied, dependents = set(), set(), {}
        while pending:
            rid, docs = pending.pop()
            token = (id(docs), rid)
            if token in visited:
                continue
            visited.add(token)
            if rid not in allowed or rid not in docs:
                denied.add(token)
                continue
            try:
                record = docs[rid]
                dependencies = [(short_id(ref), docs) for ref in record.get('links', [])]
                if rid.startswith('Record/knowledge-'):
                    for citation in json.loads(record['payload'])['provenance']:
                        commit = citation['source_commit']
                        package = citation.get('source_package_id')
                        source_key = (package, commit)
                        dependencies.append((citation['record_id'], historical.get(source_key, {})))
                for child, child_docs in dependencies:
                    dependents.setdefault((id(child_docs), child), set()).add(token)
                    pending.append((child, child_docs))
            except (KeyError, ValueError, OSError):
                # Unresolvable provenance cannot authorize exposing its quote.
                denied.add(token)
        pending = list(denied)
        while pending:
            for parent in dependents.get(pending.pop(), ()):
                if parent not in denied:
                    denied.add(parent)
                    pending.append(parent)
        return {rid for token, rid in roots if (token, rid) not in denied}

    def search(self, query=None, *, mode='hybrid', count=10, eligible=None, purpose='research', normalized_filter=None,
               distinct_passages=False):
        from .typed_query import validate_normalized_filter, normalized_matches
        predicate=validate_normalized_filter(normalized_filter) if normalized_filter is not None else None
        ranked=isinstance(query,str) and bool(query.strip())
        if mode not in ('vector','fts','hybrid') or (not ranked and predicate is None) or (query is not None and not isinstance(query,str)):
            raise ValueError('nonempty query or normalized filter and supported search mode required')
        if type(count) is not int or count < 1:
            raise ValueError('positive result count required')
        if purpose not in ('research', 'recommendation'):
            raise ValueError('supported search purpose required')
        visible = self._visible(self.records, eligible)
        allowed = {rid for rid in visible if self.records[rid]['kind'] != 'source'}
        if eligible is not None and visible and not allowed:
            raise AtlasError('unsupported_operation',
                             'search ranks published knowledge; use evidence.read to verify a source by ID', 422)
        if purpose == 'recommendation':
            allowed = {rid for rid in allowed if self.records[rid]['kind'] != 'judgment'
                       or (self.records[rid]['status'] == 'accepted'
                           and json.loads(self.records[rid]['payload']).get('adoption', 'adopted') == 'adopted')}
        base = {'publication_commit': self.publication, 'acceptance_kind': self.receipt['acceptance_kind'],
                'interpretation': 'retrieval_only', 'purpose': purpose, 'score_type': 'ranking', 'hits': []}
        if not allowed:
            return {**base, 'status': 'no_eligible_records'}
        try:
            if predicate is not None:
                expected={rid for rid,record in self.records.items() if normalized_matches(record,predicate)}
                actual=self.graph.normalized_keys(self.receipt['graph_commit'],predicate)
                if actual!=expected:raise ValueError('native normalized result differs from selected retained content')
                allowed &= actual
                base['normalized_filter']=predicate
                if not allowed:return {**base,'status':'no_matches','graph_commit':self.receipt['graph_commit']}
                if not ranked:
                    hits=[{'record':self.records[rid],'distance':None} for rid in sorted(allowed)[:count]]
                    return {**base,'status':'matches','score_type':'typed_filter','hits':hits,'graph_commit':self.receipt['graph_commit']}
            commit = self.receipt['graph_commit']
            chunks = {cid: (rid, start, end) for cid, rid, start, end in self.serving['chunks'] if rid in allowed}
            if not chunks:
                raise ValueError('published eligible records have no chunks')
            # Native HTTP permits at most 1000 results per page. Keep the
            # complete prefilter and selected commit across offset pages;
            # repeated chunks must not consume the record-level result count.
            chunk_ids = sorted(chunks)
            hits = [];seen = set();offset = 0
            passages = set()
            while offset < len(chunks):
                page_count = min(1000, max(32, count), len(chunks) - offset)
                body = {'q': query, 'mode': mode, 'start': offset, 'count': page_count,
                        'doc_id': chunk_ids, 'exact_commit': True}
                response = self.graph.call('POST', '/api/search/' + self.graph.database + '/local/commit/' + self.receipt['graph_commit'], body)
                self.graph.trace[-1]['request_body'] = body
                if response['headers'].get('terminusdb-data-version') != 'commit:' + self.receipt['graph_commit']:
                    raise ValueError('search served commit mismatch')
                page = response['body']
                for hit in page:
                    cid = short_id(hit['id'])
                    if cid not in chunks:
                        raise ValueError('native search returned an ineligible chunk')
                    rid, start, end = chunks[cid]
                    if rid in seen:
                        continue
                    seen.add(rid)
                    record = self.records[rid]
                    if distinct_passages and record['kind'] in ('statement', 'relation', 'attribute'):
                        payload = json.loads(record['payload'])
                        wiki_page, quote = payload.get('wiki_page'), payload.get('quote')
                        if wiki_page and quote:
                            key = (payload.get('package_id'), wiki_page, quote)
                            if key in passages:
                                continue
                            passages.add(key)
                    hits.append({'record': record, 'distance': hit.get('distance'),
                                 'matched_span': {'start': start, 'end': end}})
                if len(hits) >= count or len(page) < page_count:
                    break
                offset += page_count
            return {**base, 'status': 'matches' if hits else 'no_matches', 'hits': hits[:count],
                    'graph_commit': self.receipt['graph_commit']}
        except (RuntimeError, ValueError, OSError, KeyError, TypeError):
            return {**base, 'status': 'technical_error', 'reason': 'exact search projection unavailable or inconsistent'}

    def retrieve_evidence(self, record_id):
        if record_id not in self._visible(self.records, (record_id,)):
            return None
        return {'publication_commit': self.publication, 'record': self.records[record_id],
                'acceptance_kind': self.receipt['acceptance_kind']}

    def inspect_source(self, result):
        """Recover the requested rendering from archival data when available."""
        record = result['record']
        if record['kind'] != 'source':
            return result
        archived = self._archive_sources({record['@id']})
        if record['@id'] not in archived:
            return {**result, 'source_archive': 'unavailable'}
        return {**result, 'record': archived[record['@id']], 'source_archive': 'available'}

    def _archive_sources(self, source_ids):
        from .serving import source_metadata

        content = self.receipt['content_commit']
        try:
            snapshot = self.store.read(content)
            return {row['@id']: row for row in records_for(snapshot, content)
                    if row['@id'] in source_ids and source_metadata(row) == self.records[row['@id']]}
        except (KeyError, OSError, ValueError):
            return {}

    def answer(self, record_id, context, *, valid_at=None):
        visible = self._visible(self.records)
        if record_id not in visible:
            return None
        semantic = {rid: json.loads(r['payload']) for rid,r in self.records.items()
                    if rid in visible and rid.startswith('Record/knowledge-')}
        if record_id not in semantic:
            return {'status': 'retrieval_only', 'result': None, 'publication_commit': self.publication}
        base = {'publication_commit': self.publication, 'graph_commit': self.receipt['graph_commit'],
                'acceptance_kind': self.receipt['acceptance_kind']}
        try:
            # An application answer must use the exact published graph as well
            # as its canonical Git content, never a current-branch substitute.
            self._verify_graph_records(semantic.keys())
            evaluation = assess(semantic, record_id, context, valid_at=valid_at)
            record = semantic[record_id]
            conflicts = evaluation['conflicts']
            status = evaluation['status']
            grounds = [];visited = {record_id}
            def collect(rid):
                for group in semantic[rid].get('support_sets', []):
                    for child in group:
                        if child in semantic and child not in visited:
                            visited.add(child);grounds.append(semantic[child]);collect(child)
            collect(record_id)
            unknowns = list(evaluation['missing_conditions'])
            questions = ['Confirm '+', '.join(unknowns)] if unknowns else []
            if status == 'insufficient' and 'required_ground_unavailable' in evaluation['reasons']:
                missing = evaluation['missing_grounds']
                unknowns += ['Required ground: '+rid for rid in missing]
                if missing:
                    questions.append('Provide reviewed evidence for required grounds unavailable in this publication: '+', '.join(missing))
            return {**base, 'status': status, 'result': record['text'] if status in ('supported', 'conditional') else None,
                    'conditions': record.get('conditions', {}), 'grounds': grounds,
                    'experience': evaluation['independent_episodes'], 'unknowns': unknowns,
                    'clarification': '; '.join(questions) if questions else None,
                    'reasons': evaluation['reasons'], 'conflicts': [semantic[rid] for rid in conflicts],
                    'provenance': record['provenance'], 'assessment': evaluation,
                    'declared_opposition': evaluation['declared_opposition'],
                    'revision_reason': record.get('reason')}
        except (RuntimeError, ValueError, OSError, KeyError, TypeError):
            return {**base, 'status': 'technical_error', 'result': None,
                    'reason': 'exact application projection unavailable or inconsistent'}

    def _verify_graph_records(self, record_ids):
        commit = self.receipt['graph_commit']
        # Source links resolve through the compact provenance in the publication.
        knowledge_ids = {rid for rid in record_ids if self.records[rid]['kind'] != 'source'}
        if not knowledge_ids:
            self.graph.require_commit(commit)
            return
        docs = self.graph.documents_by_id(commit, knowledge_ids)
        projected = {short_id(row['@id']): row for row in docs if row['@type'] == 'Record'}
        if projected.keys() != knowledge_ids or len(docs) != len(knowledge_ids):
            raise ValueError('graph membership differs from published knowledge')
        for rid, row in projected.items():
            record = self.records[rid]
            if (row['payload'] != record['payload']
                    or set(map(short_id, row.get('links', []))) != set(record.get('links', []))):
                raise ValueError('graph content differs from published knowledge')

    def graph_neighborhood(self, record_id, *, depth=None, result_limit=None):
        bounded = depth is not None or result_limit is not None
        if depth is not None and (type(depth) is not int or depth < 0):
            raise ValueError('nonnegative integer depth required')
        if result_limit is not None and (type(result_limit) is not int or result_limit < 1):
            raise ValueError('positive integer result limit required')
        visible = self._visible(self.records)
        if record_id not in visible:
            return None
        try:
            if not bounded:
                outgoing = set(self.records[record_id].get('links', [])) & visible
                incoming = {rid for rid in visible if record_id in self.records[rid].get('links', [])}
                self._verify_graph_records({record_id} | outgoing | incoming)
                return {'publication_commit': self.publication, 'record': self.records[record_id],
                        'outgoing': [self.records[rid] for rid in sorted(outgoing)],
                        'incoming': [self.records[rid] for rid in sorted(incoming)]}
            return self._expand_graph(record_id, visible, self.serving['graph'], depth, result_limit)
        except (RuntimeError, ValueError, OSError, KeyError, TypeError):
            if not bounded:
                raise
            return {'publication_commit': self.publication, 'status': 'technical_error',
                    'complete': False, 'absence_proven': False,
                    'reason': 'exact graph projection unavailable or inconsistent'}

    def _expand_graph(self, record_id, visible, neighborhood, depth, result_limit):
        max_depth = 1 if depth is None else depth
        limit = len(visible) if result_limit is None else result_limit
        edges, by_endpoint = neighborhood['edges'], neighborhood['by_endpoint']
        selected = [record_id]
        seen = {record_id}
        paths = {record_id: {'snapshot': self.publication, 'nodes': [record_id], 'edges': []}}
        queue = [(record_id, 0)]
        truncated = False

        def visible_edge(edge):
            return edge['from'] in visible and edge['to'] in visible and edge['id'] in visible

        for rid, distance in queue:
            if distance >= max_depth:
                continue
            neighbors = {}
            for index in by_endpoint.get(rid, []):
                edge = edges[index]
                if not visible_edge(edge):
                    continue
                target = edge['to'] if edge['from'] == rid else edge['from']
                previous = neighbors.get(target)
                if previous is None or previous['representation'] == 'native_link':
                    neighbors[target] = edge
            for target in sorted(neighbors):
                if target in seen:
                    continue
                if len(selected) == limit:
                    truncated = True
                    break
                seen.add(target)
                selected.append(target)
                paths[target] = {'snapshot': self.publication, 'nodes': paths[rid]['nodes'] + [target],
                                 'edges': paths[rid]['edges'] + [neighbors[target]]}
                queue.append((target, distance + 1))
            if truncated:
                break
        indices = {index for rid in selected for index in by_endpoint.get(rid, [])}
        displayed = [edges[index] for index in sorted(indices) if visible_edge(edges[index])
                     and edges[index]['from'] in seen and edges[index]['to'] in seen]
        self._verify_graph_records(seen | {edge['id'] for edge in displayed})
        return {'publication_commit': self.publication, 'graph_commit': self.receipt['graph_commit'],
                'status': 'partial' if truncated else 'ok', 'ids': selected,
                'records': [self.records[rid] for rid in selected], 'edges': displayed,
                'paths': [paths[rid] for rid in selected], 'depth': max_depth,
                'truncated': truncated, 'complete': not truncated,
                'completeness_scope': 'requested depth in the current visible graph',
                'absence_proven': False}

    def history(self, record_id):
        result = [];current = self.publication
        while current:
            state = self._state(current)
            records = state['records']
            if record_id in self._visible(records, (record_id,), grounds=state['grounds']):
                receipt = self.chain[current]
                entry = {'publication_commit': current, 'accepted_at': receipt['accepted_at'],
                         'acceptance_kind': receipt['acceptance_kind'], 'acceptance_channel': receipt['acceptance_channel'],
                         'record': records[record_id], 'matching_decision_receipt': self.matching_decision_receipt(current)}
                result.append(entry)
            current = self.chain[current]['previous_publication']
        return result

    def diff(self, before, after, record_id=None):
        before_state, after_state = self._state(before), self._state(after)
        left, right = before_state['records'], after_state['records']
        left_visible = self._visible(left, grounds=before_state['grounds'])
        right_visible = self._visible(right, grounds=after_state['grounds'])
        result = []
        for rid in sorted(set(left) | set(right)):
            if record_id is not None and rid != record_id:
                continue
            if (rid in left and rid not in left_visible) or (rid in right and rid not in right_visible):
                continue
            if left.get(rid) != right.get(rid):
                result.append({'id': rid, 'before': left.get(rid), 'after': right.get(rid)})
        return result
