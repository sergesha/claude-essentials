"""One private materialization receipt per registered acceptance operation."""
import hashlib
import json
import re

from ..atomic import write_private
from ..contracts import UnsupportedAtlasFormat


class ProjectionCheckpoint:
    def __init__(self, root, binding, *, resuming):
        directory = root / 'projection'
        self.path = directory / 'checkpoint.json'
        self.binding = dict(binding, operation=root.name)
        self.target = self.maximum = self.phase = None
        if directory.is_symlink() or self.path.is_symlink():
            raise ValueError('unsafe projection checkpoint path')
        if not resuming and not directory.exists():
            return
        try:
            raw = json.loads(self.path.read_text())
            state = raw['state']
            target, maximum = state['target'], state['maximum']
            if (raw['digest'] != self.digest(state) or state['binding'] != self.binding
                    or state['phase'] not in ('materialized', 'dispatching', 'waiting')
                    or not isinstance(target, str) or not re.fullmatch('[a-zA-Z0-9_-]+', target)
                    or maximum is not None and (type(maximum) is not int or maximum < 0)):
                raise ValueError()
        except (ValueError, KeyError, TypeError, OSError) as exc:
            raise ValueError('unverified projection checkpoint, inspect original operation') from exc
        if state.get('projection_scope') != 'knowledge':
            raise UnsupportedAtlasFormat('checkpoint requires a knowledge-only projection')
        self.phase, self.target, self.maximum = state['phase'], target, maximum

    @staticmethod
    def digest(state):
        return hashlib.sha256(json.dumps(state, sort_keys=True).encode()).hexdigest()

    def save(self, phase):
        if phase == 'replacing':
            # A directory without a valid receipt is deliberately not a fresh attempt.
            self.path.parent.mkdir(mode=0o700)
        self.phase = phase
        state = dict(phase=phase, binding=self.binding, target=self.target, maximum=self.maximum,
                     projection_scope='knowledge')
        write_private(self.path, json.dumps(dict(state=state, digest=self.digest(state))))

    def advance(self, count):
        self.maximum = count
        self.save('waiting')
