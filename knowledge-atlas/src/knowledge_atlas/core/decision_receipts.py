"""Validate portable canonical decision references independently of service state."""
from datetime import datetime
import json
import re
import subprocess
from ..contracts import ATTRIBUTION_CHANNELS, require_canonical_uuid
from .git_store import commit_parents, git

DECISIONS = 'refs/knowledge-atlas/decisions/'


def validate_attribution(record):
    if not isinstance(record, dict) or type(record.get('schema_version')) is not int or record['schema_version'] != 1:
        raise ValueError('unsupported service decision record')
    require_canonical_uuid(record.get('decision_id'))
    if 'operation_id' in record:
        require_canonical_uuid(record['operation_id'])
    if record.get('attribution_channel') not in ATTRIBUTION_CHANNELS or record.get('kind') not in ('human', 'synthetic'):
        raise ValueError('invalid decision attribution')
    if any(not isinstance(record.get(key), str) or not record[key].strip() for key in ('actor', 'reason', 'decided_at')):
        raise ValueError('missing decision attribution')
    if datetime.fromisoformat(record['decided_at'].replace('Z', '+00:00')).tzinfo is None:
        raise ValueError('decision timezone required')
    if not isinstance(record.get('request_sha256'), str) or not re.fullmatch(r'[0-9a-f]{64}', record['request_sha256']):
        raise ValueError('decision request digest required')


def decision_inventory(store, *, decision_id=None):
    return _decision_entries(store, decision_id, verify_closure=True)


def _decision_entries(store, decision_id, *, verify_closure):
    pattern = DECISIONS
    if decision_id is not None:
        require_canonical_uuid(decision_id)
        pattern += decision_id
    entries = []
    for line in git(store.root, 'for-each-ref', '--format=%(refname) %(objectname)', pattern).splitlines():
        ref, oid = line.split()
        if decision_id is not None and ref != pattern:
            continue
        try:
            if verify_closure:
                store.read(oid)
            receipt = json.loads(git(store.root,'show',oid+':atlas-decision.json'))
            validate_attribution(receipt)
            if ref != DECISIONS+receipt['decision_id']:
                raise ValueError('ref and receipt disagree')
            if receipt['action'] not in ('accept','reject','revise'):
                raise ValueError('invalid decision action')
            required = ['candidate','base_publication']
            if receipt['action'] == 'accept': required.append('accepted_content')
            if receipt['action'] == 'revise': required.append('revised_candidate')
            parents = []
            for key in required:
                referenced = receipt[key]
                if key == 'base_publication' and referenced is None: continue
                if not isinstance(referenced,str) or not re.fullmatch(r'[0-9a-f]{40}|[0-9a-f]{64}',referenced):
                    raise ValueError('exact referenced commit required')
                if verify_closure:
                    snapshot = store.read(referenced)
                    if key == 'accepted_content':
                        from .publication import Publications
                        review = Publications(store)._accepted_review(referenced, snapshot['manifest'])
                        if not _matches_review(receipt, review):
                            raise ValueError('decision disagrees with its accepted review')
                if referenced not in parents:
                    parents.append(referenced)
            if commit_parents(store.root, oid) != parents:
                raise ValueError('decision parents disagree with its referenced effects')
            changed = git(store.root, 'diff-tree', '-r', '--no-renames', '--ignore-submodules=none',
                          '--name-only', receipt['candidate'], oid)
            if changed != 'atlas-decision.json':
                raise ValueError('decision tree differs from its reviewed candidate')
            entries.append({'ref':ref,'commit':oid,'receipt':receipt})
        except (ValueError,KeyError,TypeError,AttributeError,OSError) as error:
            raise ValueError('invalid decision '+ref+': '+str(error)) from error
    return entries


def _matches_review(receipt, review):
    return (receipt['action'] == review['decision'] == 'accept'
            and receipt['candidate'] == review['candidate_commit']
            and receipt['decided_at'] == review['accepted_at']
            and receipt.get('operation_id') == review.get('operation_id')
            and all(receipt[key] == review[key] for key in
                    ('base_publication', 'decision_id', 'request_sha256', 'actor', 'kind', 'reason', 'attribution_channel')))


def matching_decision_receipt(store, publication):
    """Check acceptance evidence and the reviewed candidate's direct parent link."""
    if publication is None:
        return False
    content = publication['content_commit']
    try:
        review = json.loads(git(store.root, 'show', content+':review.json'))
        validate_attribution(review)
        # The publication's owner already validates the package closure. Descending
        # into it again here would recursively re-read included wrappers.
        entries = _decision_entries(store, review['decision_id'], verify_closure=False)
        if len(entries) != 1:
            return False
        receipt = entries[0]['receipt']
        matches = (_matches_review(receipt, review) and receipt['accepted_content'] == content
                   and receipt['base_publication'] == publication['previous_publication']
                   and receipt['decided_at'] == publication['accepted_at']
                   and receipt['kind'] == publication['acceptance_kind']
                   and receipt['attribution_channel'] == publication['acceptance_channel'])
    except (ValueError, KeyError, TypeError, AttributeError):
        return False
    if matches and commit_parents(store.root, content) != [review['candidate_commit']]:
        raise ValueError('accepted content does not descend directly from the reviewed candidate')
    return matches


def review_inventory(store):
    commits = git(store.root, 'for-each-ref', '--format=%(refname) %(objectname)', 'refs/poc9/reviews/').splitlines()
    if not commits:
        return
    # Batch immutable review documents, including effects awaiting a decision.
    with subprocess.Popen(['git', '-C', str(store.root), 'cat-file', '--batch'],
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as process:
        try:
            for line in commits:
                ref, commit = line.split()
                if ref != 'refs/poc9/reviews/' + commit:
                    raise ValueError('review reference disagrees with reviewed content')
                process.stdin.write((commit + ':review.json\n').encode())
                process.stdin.flush()
                header = process.stdout.readline().split()
                if len(header) != 3 or header[1] != b'blob':
                    raise ValueError('review reference has no review document')
                review = json.loads(process.stdout.read(int(header[2])))
                if process.stdout.read(1) != b'\n':
                    raise ValueError('incomplete review document')
                validate_attribution(review)
                yield commit, review
        finally:
            process.stdin.close()
        if process.wait():
            raise ValueError('Git cat-file failed to read review documents')
