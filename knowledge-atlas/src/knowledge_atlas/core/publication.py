"""Git-owned review/content/publication history with a single CAS READY ref.

The caller supplies the explicit review decision. Synthetic exercises are stored
as synthetic; this module does not authenticate a human or evaluate truth.
"""
from datetime import datetime, timedelta, timezone
import hashlib
import json
import re
import os
from pathlib import Path
import subprocess
import tempfile
from .git_store import commit_parents, git, package_identity
from .capture_admission import check_admission, guarded_update
from .decision_receipts import matching_decision_receipt, validate_attribution
from . import serving


def _file_bytes(value):
    return value if isinstance(value, bytes) else (
        json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + '\n').encode()


def commit_files(repo, base, files, parents, message, *, gitlinks=None, remove_paths=()):
    """Create immutable data objects without changing the working tree/index."""
    with tempfile.TemporaryDirectory() as tmp:
        env = dict(os.environ, GIT_INDEX_FILE=str(Path(tmp) / 'index'),
                   GIT_AUTHOR_NAME='PoC9 data', GIT_AUTHOR_EMAIL='poc9@example.invalid',
                   GIT_COMMITTER_NAME='PoC9 data', GIT_COMMITTER_EMAIL='poc9@example.invalid')
        def run(*args, data=None):
            result = subprocess.run(['git', '-C', str(repo), *args], input=data,
                                    capture_output=True, env=env)
            if result.returncode:
                raise ValueError(f'Git {args[0]} failed (exit {result.returncode})')
            return result.stdout.decode().strip()
        run('read-tree', base)
        if remove_paths:
            run('update-index', '--force-remove', '--', *remove_paths)
        for name, value in files.items():
            oid = run('hash-object', '-w', '--stdin', data=_file_bytes(value))
            run('update-index', '--add', '--cacheinfo', '100644,' + oid + ',' + name)
        for name,oid in (gitlinks or {}).items():
            run('update-index','--add','--cacheinfo','160000,'+oid+','+name)
        tree = run('write-tree')
        args = ['commit-tree', tree]
        for parent in parents:
            args += ['-p', parent]
        return run(*args, '-m', message)


class StaleProposal(ValueError):
    """The candidate was prepared against another publication."""


class InvalidAcceptanceTime(ValueError):
    """The decision cannot be placed on the recorded acceptance timeline."""
    code = 'invalid_acceptance_time'


MAX_ACCEPTANCE_CLOCK_SKEW = timedelta(minutes=5)


def _timestamp(value):
    try:
        timestamp = datetime.fromisoformat(value.replace('Z', '+00:00'))
    except (AttributeError, TypeError, ValueError) as error:
        raise InvalidAcceptanceTime('acceptance timeline requires an ISO timestamp with timezone') from error
    if timestamp.tzinfo is None:
        raise InvalidAcceptanceTime('acceptance timeline requires a timezone')
    return timestamp


def acceptance_instant(receipt):
    """Validate the recorded acceptance against the immutable publication clock."""
    accepted = _timestamp(receipt['accepted_at'])
    published = _timestamp(receipt['published_at'])
    if accepted - min(published, datetime.now(timezone.utc)) > MAX_ACCEPTANCE_CLOCK_SKEW:
        raise InvalidAcceptanceTime('accepted_at exceeds the five-minute future allowance')
    return accepted


class Publications:
    ref = 'refs/heads/ready'
    published_refs = 'refs/knowledge-atlas/published/'
    prepared_refs = 'refs/knowledge-atlas/prepared/'
    prepared_through = 'refs/knowledge-atlas/prepared-through'

    def __init__(self, store):
        self.store = store

    def review(self, candidate, decision, profile):
        snapshot = self.store.read(candidate)
        if snapshot['manifest']['status'] != 'candidate':
            raise ValueError('review requires a candidate')
        if 'candidate_commit' in decision and decision['candidate_commit'] != candidate:
            raise ValueError('new content requires review: decision belongs to another candidate')
        if decision.get('decision') != 'accept' or decision.get('kind') not in ('human', 'synthetic'):
            raise ValueError('explicit human or synthetic acceptance decision required')
        if not decision.get('actor') or not decision.get('reason'):
            raise ValueError('review actor and reason required')
        if 'base_publication' not in decision or self.ready() != decision['base_publication']:
            raise ValueError('stale review: revalidate against current READY')
        self._check_proposal_base(snapshot['manifest'], decision['base_publication'])
        parent = self.read(decision['base_publication']) if decision['base_publication'] else None
        validate_attribution(decision)
        if decision['accepted_at'] != decision['decided_at']:
            raise ValueError('accepted_at disagrees with the decision time')
        self._check_acceptance_time(decision, acceptance_instant(parent) if parent else None)
        digest = hashlib.sha256(json.dumps(profile['profile'], sort_keys=True,
            separators=(',', ':'), ensure_ascii=False).encode()).hexdigest()
        if digest != profile['profile_id']:
            raise ValueError('profile digest mismatch')
        capture = snapshot.get('source_capture')
        oid = check_admission(self.store, capture, decision['base_publication'])
        review = {**decision, 'candidate_commit': candidate, 'control_oid': oid}
        manifest = {**snapshot['manifest'], 'status': 'accepted',
                    'accepted_at': decision['accepted_at'], 'acceptance': review,
                    'profile_id': profile['profile_id']}
        content = commit_files(self.store.root, candidate,
            {'manifest.json': manifest, 'review.json': review, 'embedding-profile.json': profile},
            [candidate], 'Record explicit review decision and accepted content')
        # Keep pending reviewed content reachable even before projections finish.
        guarded_update(self.store, capture, decision['base_publication'],
                       'refs/poc9/reviews/' + content, content, oid)
        return content

    @staticmethod
    def _check_proposal_base(manifest, base):
        if 'proposal_base_publication' not in manifest or manifest['proposal_base_publication'] != base:
            raise StaleProposal('stale proposal: rebase and review against current READY')

    @staticmethod
    def _check_acceptance_time(review, base_time):
        accepted = _timestamp(review.get('accepted_at'))
        if accepted - datetime.now(timezone.utc) > MAX_ACCEPTANCE_CLOCK_SKEW:
            raise InvalidAcceptanceTime('accepted_at is more than five minutes in the future')
        if base_time is not None and accepted < base_time:
            raise InvalidAcceptanceTime('accepted_at precedes the base publication')

    def ready(self):
        result = subprocess.run(['git', '-C', str(self.store.root), 'show-ref', '--verify', '--hash', self.ref], capture_output=True)
        if result.returncode == 1:
            return None
        if result.returncode:
            # show-ref returns 128 for a missing explicit ref on some Git versions.
            missing = subprocess.run(['git', '-C', str(self.store.root), 'show-ref', '--verify', '--quiet', self.ref])
            if missing.returncode == 1:
                return None
            raise ValueError(f'Git show-ref failed (exit {result.returncode})')
        return result.stdout.decode().strip()

    def read(self, publication, *, expected_package_id=None):
        manifest = self.store.read(publication)['manifest']
        receipt = self._read_receipt(publication, manifest)
        if expected_package_id is not None and manifest['package_id'] != expected_package_id:
            raise ValueError('publication package identity mismatch')
        return receipt

    def verify_child_receipt(self, publication, content_commit):
        """Check an edge without recursively loading the same package closure again."""
        if not isinstance(publication, str) or not re.fullmatch(r'[0-9a-f]{40}|[0-9a-f]{64}', publication):
            raise ValueError('exact child publication required')
        wrapper = json.loads(git(self.store.root, 'show', publication + ':manifest.json'))
        if package_identity(self.store.root, publication) != wrapper['package_id']:
            raise ValueError('child publication package identity mismatch')
        if self._read_receipt(publication, wrapper)['content_commit'] != content_commit:
            raise ValueError('child publication/content mismatch')

    def _ref_commit(self, ref):
        root = self.store.root
        rows = git(root, 'for-each-ref', '--format=%(refname) %(objectname) %(symref)', ref)
        for row in rows.splitlines():
            fields = row.split()
            if fields[0] == ref:
                if len(fields) != 2:
                    raise ValueError('prepared publication references must be direct')
                return fields[1]
        return None

    def serving_state(self, publication):
        """Select an independently verifiable published or prepared version."""
        if not isinstance(publication, str) or not re.fullmatch(r'[0-9a-f]{40}|[0-9a-f]{64}', publication):
            raise ValueError('exact publication required')
        root = self.store.root
        member = self._ref_commit(self.published_refs + publication)
        if member is not None:
            if member != publication:
                raise ValueError('publication membership points at a different version')
            state_revision = publication
        else:
            state_revision = self._ref_commit(self.prepared_refs + publication)
            if state_revision is not None:
                if commit_parents(root, state_revision) != [publication]:
                    raise ValueError('prepared knowledge points at a different publication')
            elif (self._ref_commit(self.prepared_through) is not None
                  or git(root, 'ls-tree', '--name-only', publication, serving.FILENAME)):
                raise ValueError('publication lacks its exact published membership')
            else:
                return None  # Legacy projects remain readable until explicitly prepared.
        state = serving.read(self.store, state_revision)
        receipt = state['receipt']
        content, previous = receipt['content_commit'], receipt['previous_publication']
        if commit_parents(root, publication) != ([previous, content] if previous else [content]):
            raise ValueError('published knowledge does not match the selected publication')
        if state['package_id'] != package_identity(root, 'HEAD'):
            raise ValueError('publication package identity mismatch')
        serving.require_receipt_blob(self.store, publication, state['publication_blob'])
        self._require_ready_projection(receipt, content)
        acceptance_instant(receipt)
        if not matching_decision_receipt(self.store, receipt):
            raise ValueError('publication lacks its matching acceptance decision')
        serving.verify_child_decisions(self.store, state['children'])
        return state

    def prepare_legacy_reads(self):
        """Validate retained publications and publish their serving data without changing IDs."""
        ready = self.ready()
        if ready is None:
            return {'publication': None, 'prepared': 0}
        root = self.store.root
        previous_marker = self._ref_commit(self.prepared_through)
        edits = [f'verify {self.ref} {ready}']
        seen = set()
        current = ready
        prepared = 0
        while current:
            if current in seen:
                raise ValueError('publication history cycle')
            seen.add(current)
            receipt = self.read(current)
            member = self._ref_commit(self.published_refs + current)
            prepared_ref = self.prepared_refs + current
            if member is not None or self._ref_commit(prepared_ref) is not None:
                self.serving_state(current)
            else:
                if git(root, 'ls-tree', '--name-only', current, serving.FILENAME):
                    raise ValueError('publication lacks its exact published membership')
                content = receipt['content_commit']
                snapshot = self.store.read(content)
                state = serving.prepare(self, snapshot, receipt, serving.receipt_blob(self.store, current))
                revision = commit_files(root, content, {serving.FILENAME: state}, [current],
                                        'Prepare retained publication for direct Knowledge Atlas reads')
                edits.append(f'create {prepared_ref} {revision}')
                prepared += 1
            current = receipt['previous_publication']
        if prepared or previous_marker != ready:
            edits.append(f'update {self.prepared_through} {ready} {previous_marker or "0" * len(ready)}')
            git(root, 'update-ref', '--stdin', data=('\n'.join(edits) + '\n').encode())
        serving.index_legacy_overrides(self.store)
        return {'publication': ready, 'prepared': prepared}

    def verify_archived_membership(self, receipts):
        """Check imported local membership against the verified READY chain."""
        root = self.store.root

        def refs(prefix):
            rows = git(root, 'for-each-ref', '--format=%(refname) %(objectname) %(symref)', prefix)
            values = {}
            for row in rows.splitlines():
                fields = row.split()
                if len(fields) != 2 or not fields[0].startswith(prefix):
                    raise ValueError('invalid archived publication membership ref')
                values[fields[0].removeprefix(prefix)] = fields[1]
            return values

        current = self.ready()
        marker = self._ref_commit(self.prepared_through)
        chain = set()
        embedded = {}
        required_prepared = set()
        past_marker = False
        while current:
            if current in chain or current not in receipts:
                raise ValueError('invalid archived READY publication chain')
            chain.add(current)
            past_marker = past_marker or current == marker
            if git(root, 'ls-tree', '--name-only', current, serving.FILENAME):
                embedded[current] = current
            elif past_marker:
                required_prepared.add(current)
            current = receipts[current]['previous_publication']
        if refs(self.published_refs) != embedded:
            raise ValueError('archived published membership refs disagree with the READY chain')
        if marker is not None and marker not in chain:
            raise ValueError('archived preparation marker is outside the READY chain')
        prepared = refs(self.prepared_refs)
        if not required_prepared.issubset(prepared) or not prepared.keys() <= chain - embedded.keys():
            raise ValueError('archived prepared membership refs disagree with the READY chain')
        for publication, revision in prepared.items():
            if commit_parents(root, revision) != [publication]:
                raise ValueError('archived prepared ref points at a different publication')
            receipt = receipts[publication]
            snapshot = self.store.read(receipt['content_commit'])
            if serving.read(self.store, revision) != serving.prepare(
                    self, snapshot, receipt, serving.receipt_blob(self.store, publication)):
                raise ValueError('archived prepared knowledge differs from reviewed content')
        return bool(chain - embedded.keys() - prepared.keys())

    @staticmethod
    def _require_ready_projection(receipt, content):
        if 'effective_accepted_at' in receipt:
            raise ValueError('unsupported effective_accepted_at in publication evidence')
        if (receipt.get('content_commit') != content or receipt.get('ready') is not True
                or not receipt.get('graph_commit')
                or receipt.get('search_checkpoint') != receipt['graph_commit']):
            raise ValueError('projection is not ready for this exact content')

    def _read_receipt(self, publication, wrapper_manifest):
        receipt = json.loads(git(self.store.root, 'show', publication + ':publication.json'))
        parents = git(self.store.root, 'show', '-s', '--format=%P', publication).split()
        content = receipt['content_commit']
        previous = receipt['previous_publication']
        if parents != ([previous, content] if previous else [content]):
            raise ValueError('publication does not reference its accepted content and previous publication')
        self._require_ready_projection(receipt, parents[-1])
        changed = git(self.store.root, 'diff-tree', '-r', '--no-renames', '--ignore-submodules=none',
                      '--name-only', content, publication)
        prepared = bool(git(self.store.root, 'ls-tree', '--name-only', publication, serving.FILENAME))
        expected = ['publication.json', serving.FILENAME] if prepared else ['publication.json']
        if changed.splitlines() != expected:
            raise ValueError('publication tree differs from reviewed content')
        manifest = json.loads(git(self.store.root, 'show', content + ':manifest.json'))
        if wrapper_manifest != manifest:
            raise ValueError('publication requires accepted content')
        review = self._accepted_review(content, manifest)
        if (review['base_publication'] != previous
                or review['kind'] != receipt['acceptance_kind']
                or receipt.get('acceptance_channel') != review['attribution_channel']
                or review['accepted_at'] != receipt['accepted_at']
                or receipt['profile_id'] != manifest['profile_id']):
            raise ValueError('publication metadata disagrees with accepted content')
        accepted = acceptance_instant(receipt)
        if previous:
            predecessor = json.loads(git(self.store.root, 'show', previous + ':publication.json'))
            if accepted < acceptance_instant(predecessor):
                raise InvalidAcceptanceTime('accepted_at precedes the base publication')
        if not matching_decision_receipt(self.store, receipt):
            raise ValueError('publication lacks its matching acceptance decision')
        if prepared:
            state = serving.read(self.store, publication)
            serving.require_receipt_blob(self.store, publication, state['publication_blob'])
            if state['receipt'] != serving.compact_receipt(receipt):
                raise ValueError('published knowledge projection disagrees with publication receipt')
        return receipt

    def _accepted_review(self, content, manifest):
        if manifest.get('status') != 'accepted':
            raise ValueError('publication requires accepted content')
        review = json.loads(git(self.store.root, 'show', content + ':review.json'))
        if (not isinstance(review, dict) or review.get('decision') != 'accept'
                or manifest.get('acceptance') != review or review.get('accepted_at') != manifest.get('accepted_at')):
            raise ValueError('accepted_at or review metadata disagrees with accepted content')
        validate_attribution(review)
        if (review.get('candidate') != review.get('candidate_commit') or review.get('action') != 'accept'
                or review['accepted_at'] != review['decided_at']):
            raise ValueError('accepted content disagrees with decision basis')
        if git(self.store.root, 'show', '-s', '--format=%P', content).split() != [review.get('candidate_commit')]:
            raise ValueError('accepted content does not descend directly from the reviewed candidate')
        return review

    def publish(self, content, build_projection):
        snapshot = self.store.read(content)
        if snapshot['manifest']['status'] != 'accepted':
            raise ValueError('unreviewed candidate cannot be published')
        review = self._accepted_review(content, snapshot['manifest'])
        previous = self.ready()
        parent = self.read(previous) if previous else None
        if parent and parent['content_commit'] == content:
            return previous  # Reconcile a successful CAS whose acknowledgement was lost.
        if review['base_publication'] != previous:
            raise ValueError('stale review: revalidate against current READY')
        self._check_proposal_base(snapshot['manifest'], previous)
        self._check_acceptance_time(review, acceptance_instant(parent) if parent else None)
        metadata = {'content_commit': content, 'previous_publication': previous, 'acceptance_kind': review['kind'],
                    'accepted_at': review['accepted_at'], 'acceptance_channel': review['attribution_channel']}
        if not matching_decision_receipt(self.store, metadata):
            raise ValueError('publication requires its matching acceptance decision')
        capture = snapshot.get('source_capture')
        oid = check_admission(self.store, capture, previous)
        serving.index_legacy_overrides(self.store)
        receipt = dict(build_projection(content))
        serving_chunks = receipt.pop('serving_chunks', None)
        if receipt.get('profile_id') != snapshot['manifest']['profile_id']:
            raise ValueError('projection profile does not match accepted content')
        self._require_ready_projection(receipt, content)
        publication = {**receipt, **metadata, 'published_at': datetime.now().astimezone().isoformat()}
        publication_bytes = _file_bytes(publication)
        publication_blob = git(self.store.root, 'hash-object', '--stdin', data=publication_bytes)
        parents = [previous, content] if previous else [content]
        result = commit_files(self.store.root, content, {
            'publication.json': publication_bytes,
            serving.FILENAME: serving.prepare(self, snapshot, publication, publication_blob, serving_chunks),
        }, parents,
                              'Publish consistent accepted atlas slice')
        try:
            guarded_update(self.store, capture, previous, self.ref, result, oid,
                           membership_ref=self.published_refs + result)
        except ValueError as error:
            # A competing publisher may have won while this projection was built.
            current = self.ready()
            if current and self.read(current)['content_commit'] == content:
                return current
            raise ValueError('stale publication: READY changed; semantic revalidation required') from error
        return result
