"""Supervise one native index read at a time without retaining response bodies."""
from collections import deque
import json
import math
from queue import Empty, Queue
from threading import Thread
import time
from urllib.error import URLError

from ..atomic import write_private


def valid_idle(value):
    return (type(value) in (float, int) and 0 < value <= 1e308
            and math.isfinite(value))


class Progress:
    """A first observation can still belong to the previous engine push."""

    def __init__(self, target, maximum=None):
        self.target = target
        self.maximum = maximum
        self.previous = self.total = self.advance = None
        self.rate = self.eta = self.delta = None

    def observe(self, sample, now):
        sample = sample if isinstance(sample, dict) else {}
        branch, engine = sample.get('branch_processing'), sample.get('engine')
        count = engine.get('processed_documents') if isinstance(engine, dict) else None
        if (not isinstance(branch, dict) or branch.get('current_commit') != self.target
                or type(count) is not int or count < 0):
            self.previous = self.total = self.advance = None
            self.rate = self.eta = self.delta = None
            return False
        previous, total = self.previous, self.total
        self.previous = count
        reported = engine.get('total_documents')
        self.total = reported if type(reported) is int and reported >= count else None
        self.delta = None if previous is None else count - previous
        if self.total != total:
            self.eta = None
        if previous is None or count < previous:
            self.advance = self.rate = self.eta = None
            return False
        if count == previous or (self.maximum is not None and count <= self.maximum):
            return False
        if self.advance is not None and now > self.advance:
            self.rate = (count - self.maximum) / (now - self.advance)
            if total is not None and self.total == total:
                self.eta = (total - count) / self.rate
        self.maximum, self.advance = count, now
        return True


class IndexEvidence:
    """Keep terminal and warning events even as old samples roll off."""

    def __init__(self, path, operation):
        self.path = path
        self.samples = deque(maxlen=64)
        self.summary = {'operation': operation}
        self.last_flush = -5

    def __call__(self, event):
        if event['event'] == 'sample':
            self.samples.append(event)
            if event['elapsed'] - self.last_flush < 5:
                return
        else:
            self.summary[event['event']] = event
        self.last_flush = event.get('elapsed', 0)
        write_private(self.path, json.dumps(dict(self.summary, samples=list(self.samples))))


def _reader(read, requests, replies):
    # A blocked socket may outlive this wait. It must not publish or start another read.
    while requests.get():
        try:
            replies.put((read(), None))
        except (json.JSONDecodeError, UnicodeDecodeError):
            replies.put((None, 'decode'))
        except (TimeoutError, URLError) as exc:
            if isinstance(exc, TimeoutError) or isinstance(getattr(exc, 'reason', None), TimeoutError):
                replies.put((None, 'timeout'))
            else:
                replies.put((None, 'transport'))
        except Exception:
            replies.put((None, 'read_failed'))


def wait_for_index(read, target, *, idle_seconds=300, warning_seconds=60,
                   emit=None, clock=time, cancelled=None, maximum=None, save=None, on_first_status=None):
    if not valid_idle(idle_seconds):
        raise ValueError('invalid index_idle_seconds')
    progress = Progress(target, maximum)
    started = last = clock.monotonic()
    warned = False
    reason = 'interrupted'
    requests, replies = Queue(), Queue()

    def report(event, **details):
        if emit is not None:
            now = clock.monotonic()
            emit(dict(event=event, phase='index', target=target, elapsed=now-started,
                      idle=now-last, maximum=progress.maximum, **details))

    def check(now):
        nonlocal warned, reason
        if cancelled is not None and cancelled():
            reason = 'cancelled'
            raise RuntimeError('index wait cancelled')
        if not warned and now >= started + warning_seconds and started + warning_seconds < last + idle_seconds:
            warned = True
            report('warning')
        if now >= last + idle_seconds:
            reason = 'idle'
            raise RuntimeError('exact index is not ready: idle limit reached')

    report('start')
    Thread(target=_reader, args=(read, requests, replies), daemon=True).start()
    try:
        while True:
            before = clock.monotonic()
            check(before)
            requests.put(True)
            while True:
                now = clock.monotonic()
                deadline = last + idle_seconds
                if not warned:
                    deadline = min(deadline, started + warning_seconds)
                try:
                    sample, failure = replies.get(timeout=min(.25, max(0, deadline-now)))
                    break
                except Empty:
                    check(clock.monotonic())
            now = clock.monotonic()
            if now > last + idle_seconds or (cancelled is not None and cancelled()):
                check(now)
            if failure not in (None, 'timeout', 'decode'):
                reason = failure
                raise RuntimeError('index status read failed')
            if isinstance(sample, dict):
                if sample.get('error'):
                    reason = 'engine'
                    raise RuntimeError('native index engine reported an error')
                if sample.get('last_indexed_commit') == target:
                    reason = 'ready'
                    return sample
            check(now)
            # Only the waiting caller may start work. A late reader cannot dispatch.
            if on_first_status is not None and failure is None:
                on_first_status(sample)
                on_first_status = None
            if progress.observe(sample, now):
                if save is not None:
                    save(progress.maximum)
                last = now
            report('sample', processed=progress.previous, total=progress.total,
                   delta=progress.delta, rate=progress.rate, eta=progress.eta,
                   latency=now-before, error=failure)
            wake = min(now + .25, last + idle_seconds)
            if not warned:
                wake = min(wake, started + warning_seconds)
            clock.sleep(max(0, wake-clock.monotonic()))
    finally:
        requests.put(False)
        report('exit', reason=reason)
