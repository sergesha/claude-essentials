"""Bound Atlas provider dispatches. Native model internals are opaque."""
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import asdict, dataclass
import hashlib
import json
from pathlib import Path
from threading import Lock

from ..atomic import write_private
from ..providers.base import ProviderError


_unit = ContextVar('provider_request_unit', default=None)


@contextmanager
def request_unit(source, original, *, correction=False):
    """Keep the original identity when a correction changes the prompt."""
    token = _unit.set((source, original, correction))
    try:
        yield
    finally:
        _unit.reset(token)


@dataclass(frozen=True)
class Policy:
    max_attempts: int = 4
    transport_retries: int = 2
    corrections: int = 1
    consecutive_failures: int = 3
    allow_uncertain_replay: bool = False

    @classmethod
    def parse(cls, values):
        try:
            policy = cls(**values)
        except TypeError as exc:
            raise ProviderError('unsupported_configuration', 'invalid provider recovery settings') from exc
        for key, value in asdict(policy).items():
            if key == 'allow_uncertain_replay':
                valid = type(value) is bool
            else:
                valid = type(value) is int and value >= int(key in ('max_attempts', 'consecutive_failures'))
            if not valid:
                raise ProviderError('unsupported_configuration', 'invalid recovery setting: ' + key)
        return policy


def _digest(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def read_attempt(path):
    state = json.loads(path.read_text())
    counts = [state[k] for k in ('attempts', 'transports', 'corrections')]
    if (any(type(n) is not int or n < 0 for n in counts)
            or state['attempts'] != 1 + state['transports'] + state['corrections']
            or not isinstance(state['history'], list)
            or len(state['history']) != state['attempts']
            or state['history'][-1].get('outcome') != state['outcome']
            or state['outcome'] not in ('response', 'retry')):
        raise ValueError()
    return state


class Recovery:
    """One writer per operation. Hold the lock only while changing the ledger."""

    def __init__(self, policy, root, operation_id):
        self.policy = policy
        self.root = Path(root)
        self.operation_id = operation_id
        self.lock = Lock()
        # An operation freezes one provider and model for each stage.
        self.stopped = set()
        self.streaks = {}

    def outcome(self, stage, error=None):
        with self.lock:
            if stage in self.stopped:
                return
            if error is None:
                self.streaks.pop(stage, None)
                return
            code = getattr(error, 'code', type(error).__name__)
            previous, count = self.streaks.get(stage, (None, 0))
            count = count + 1 if previous == code else 1
            self.streaks[stage] = code, count
            systemic = getattr(error, 'systemic', False)
            if systemic or count >= self.policy.consecutive_failures:
                self.stopped.add(stage)
                return dict(stage=stage, category=code, count=count,
                            reason='systemic' if systemic else 'consecutive_failures')

    def attempts(self, stage, profile, request):
        source, original, repair = _unit.get() or (None, request, False)
        key = _digest([self.operation_id, asdict(profile), stage, source, original])
        path = self.root / key / 'state.json'
        transport = False
        while True:
            with self.lock:
                if stage in self.stopped:
                    raise ProviderError('dispatch_stopped', 'stage dispatch is stopped')
                state = self._reserve(path, stage, repair, transport)
            yield self._attempt(path, state)
            transport = True

    @staticmethod
    def page_identity(filename, request):
        return _digest([filename, request])

    def _reserve(self, path, stage, repair, transport):
        policy = self.policy
        if not path.parent.exists():
            path.parent.mkdir(parents=True, mode=0o700)
            state = dict(stage=stage, policy=asdict(policy), attempts=0,
                         transports=0, corrections=0, duplicate_cost_risk=False, history=[])
            if stage == 'open' and _unit.get():
                state['page'] = self.page_identity(*_unit.get()[:2])
        else:
            try:
                state = read_attempt(path)
                if state['stage'] != stage or state['policy'] != asdict(policy):
                    raise ValueError()
            except (OSError, KeyError, TypeError, ValueError, AttributeError) as exc:
                raise ProviderError('unsafe_replay', 'unverified or interrupted provider attempt') from exc
        if state['attempts'] >= policy.max_attempts:
            raise ProviderError('attempt_limit', 'provider attempt limit reached')
        if transport:
            if state.get('outcome') != 'retry' or state['transports'] >= policy.transport_retries:
                raise ProviderError('attempt_limit', 'transport retry limit reached')
            state['transports'] += 1
        elif repair:
            if state.get('outcome') != 'response' or state['corrections'] >= policy.corrections:
                raise ProviderError('attempt_limit', 'correction not available')
            state['corrections'] += 1
        elif state['attempts']:
            raise ProviderError('unsafe_replay', 'duplicate provider dispatch')
        kind = 'transport' if transport else 'correction' if repair else 'initial'
        state.update(attempts=state['attempts'] + 1, outcome='dispatching', delivery='unknown')
        state['history'].append(dict(kind=kind, outcome='dispatching', delivery='unknown'))
        write_private(path, json.dumps(state))
        return state

    @contextmanager
    def _attempt(self, path, state):
        try:
            yield
        except ProviderError as error:
            uncertain = error.delivery == 'unknown'
            authorized = error.delivery == 'unsent' or (uncertain and self.policy.allow_uncertain_replay)
            retry = (error.transient and authorized and not error.systemic
                     and state['transports'] < self.policy.transport_retries
                     and state['attempts'] < self.policy.max_attempts)
            if retry and uncertain:
                state['duplicate_cost_risk'] = True
            self._finish(path, state, 'retry' if retry else 'failed', error.delivery)
            if not retry:
                # The page worker reports open only after all reference and coverage checks.
                if state['stage'] != 'open':
                    self.outcome(state['stage'], error)
                raise
        except Exception:
            self._finish(path, state, 'failed', 'unknown')
            raise
        else:
            self._finish(path, state, 'response', 'received')

    @staticmethod
    def _finish(path, state, outcome, delivery):
        state.update(outcome=outcome, delivery=delivery)
        state['history'][-1].update(outcome=outcome, delivery=delivery)
        write_private(path, json.dumps(state))
