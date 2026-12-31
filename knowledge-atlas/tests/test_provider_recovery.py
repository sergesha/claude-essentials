"""Count Atlas dispatches without invoking a real model."""
import asyncio
import errno
import os
import json

import pytest

from knowledge_atlas.core.model_config import ConfiguredModels
from knowledge_atlas.providers.base import ProviderError
from knowledge_atlas.providers.config import default_profiles


class Scripted:
    def __init__(self, *outcomes):
        self.outcomes = list(outcomes)
        self.calls = []

    def identity(self, profile, stage):
        return {'cli_version': 'test', 'adapter_sha256': 'test'}

    def structured(self, request, profile, evidence):
        self.calls.append((request, evidence))
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome

    async def wiki(self, *args):
        return self.structured(*args)


def models(root, provider, **policy):
    config = default_profiles()
    return ConfiguredModels(config=config, providers={p['provider']: provider for p in config.values()},
                            evidence=root / 'calls', recovery=policy, operation_id='test')


def transient(delivery='unsent'):
    err = ProviderError('provider_failed', 'sentinel')
    err.delivery = delivery
    err.transient = True
    return err


@pytest.mark.parametrize('stage', ['wiki', 'open'])
def test_replay_proven_unsent(tmp_path, stage):
    spy = Scripted(transient(), transient(), {'ok': True})
    configured = models(tmp_path, spy)
    request = {'operation': stage}
    result = asyncio.run(configured.wiki(request)) if stage == 'wiki' else configured(request)
    assert result == {'ok': True}
    assert len({path for _, path in spy.calls}) == 3


@pytest.mark.parametrize('error', [transient('unknown'), ProviderError('provider_failed', 'exit'),
                                   ProviderError('provider_unavailable', 'missing'), TimeoutError()])
def test_uncertain_or_permanent_not_automatically_replayed(tmp_path, error):
    spy = Scripted(error, {})
    with pytest.raises((ProviderError, TimeoutError)):
        models(tmp_path, spy)({'operation': 'open'})
    assert len(spy.calls) == 1


def test_scoped_grant_with_limits(tmp_path):
    spy = Scripted(transient('unknown'), {'ok': True})
    assert models(tmp_path, spy, allow_uncertain_replay=True)({'operation': 'open'})
    history, = (tmp_path / 'calls').glob('attempts/*/state.json')
    data = json.loads(history.read_text())
    assert data['attempts'] == 2 and data['duplicate_cost_risk']
    assert 'sentinel' not in history.read_text()


@pytest.mark.parametrize('settings', [{'max_attempts': False}, {'max_attempts': 0},
                                      {'transport_retries': -1}, {'consecutive_failures': 0},
                                      {'allow_uncertain_replay': 'yes'}, {'corrections': 1.5}])
def test_invalid_policy(tmp_path, settings):
    spy = Scripted({})
    with pytest.raises(ProviderError, match='recovery'):
        models(tmp_path, spy, **settings)
    assert not spy.calls


@pytest.mark.parametrize('policy', [{'transport_retries': 0}, {'max_attempts': 1}])
def test_lower_bound_wins(tmp_path, policy):
    spy = Scripted(transient(), {})
    with pytest.raises(ProviderError):
        models(tmp_path, spy, **policy)({'operation': 'open'})
    assert len(spy.calls) == 1


def test_interrupted_dispatch_and_unreadable_history(tmp_path):
    spy = Scripted(InterruptedError(), {})
    request = {'operation': 'open'}
    with pytest.raises(InterruptedError):
        models(tmp_path, spy)(request)
    with pytest.raises(ProviderError):
        models(tmp_path, spy)(request)
    history, = (tmp_path / 'calls').glob('attempts/*/state.json')
    history.write_text('broken')
    with pytest.raises(ProviderError):
        models(tmp_path, spy)(request)
    assert len(spy.calls) == 1


@pytest.mark.parametrize('sequence', [
    [transient(), transient(), {'bad': 1}, {'ok': 1}],
    [{'bad': 1}, transient(), transient(), {'ok': 1}]])
def test_repair_and_transport_share_one_budget(tmp_path, sequence):
    from knowledge_atlas.core.provider_recovery import request_unit
    spy = Scripted(*sequence)
    configured = models(tmp_path, spy)
    with request_unit('source', 'original'):
        assert configured({'operation': 'open'}) == {'bad': 1}
    with request_unit('source', 'original', correction=True):
        assert configured({'operation': 'open', 'error': 'bad'}) == {'ok': 1}
    with request_unit('source', 'original', correction=True), pytest.raises(ProviderError):
        models(tmp_path, spy)({'operation': 'open', 'error': 'different'})
    assert len(spy.calls) == 4


@pytest.mark.parametrize('launch', ['version', 'adapter'])
@pytest.mark.parametrize('code, transient', [(errno.EAGAIN, True), (errno.ENOMEM, True),
                                             (errno.ENOENT, False), (errno.EACCES, False)])
def test_codex_prelaunch_error_is_proven_unsent(tmp_path, monkeypatch, launch, code, transient):
    from knowledge_atlas.providers.codex import CodexProvider
    from knowledge_atlas.providers.config import resolve_profile
    provider = CodexProvider()
    if launch == 'adapter':
        monkeypatch.setattr(provider, 'identity', lambda *_: {})

    def unavailable(*a, **kw):
        raise OSError(code, 'launch failed')

    monkeypatch.setattr('subprocess.Popen', unavailable)
    with pytest.raises(ProviderError) as err:
        provider.structured({'operation': 'open'}, resolve_profile(default_profiles(), 'open'),
                            tmp_path / 'provider')
    assert err.value.delivery == 'unsent'
    assert err.value.transient is transient
    assert err.value.systemic is not transient


@pytest.mark.parametrize('outcome', [{'ok': True}, TimeoutError()])
def test_delivery_is_specific_to_each_attempt(tmp_path, outcome):
    spy = Scripted(transient(), outcome, {})
    configured = models(tmp_path, spy)
    request = {'operation': 'open'}
    if isinstance(outcome, TimeoutError):
        with pytest.raises(TimeoutError):
            configured(request)
        with pytest.raises(ProviderError):
            models(tmp_path, spy)(request)
    else:
        assert configured(request) == outcome
    assert len(spy.calls) == 2
    path, = (tmp_path / 'calls').glob('attempts/*/state.json')
    data = json.loads(path.read_text())
    assert data['delivery'] == ('unknown' if isinstance(outcome, TimeoutError) else 'received')
    assert [entry['delivery'] for entry in data['history']] == ['unsent', data['delivery']]


def test_communication_failure_after_launch_is_unknown(tmp_path, monkeypatch):
    from knowledge_atlas.providers.codex import CodexProvider
    from knowledge_atlas.providers.config import resolve_profile
    from unittest.mock import MagicMock
    provider = CodexProvider()
    monkeypatch.setattr(provider, 'identity', lambda *_: {})
    process = MagicMock()
    process.communicate.side_effect = TimeoutError()
    monkeypatch.setattr('subprocess.Popen', lambda *args, **kwargs: process)
    with pytest.raises(ProviderError) as err:
        provider.structured({'operation': 'open'}, resolve_profile(default_profiles(), 'open'),
                            tmp_path / 'provider')
    assert err.value.delivery == 'unknown'
    assert err.value.transient and not err.value.systemic


@pytest.mark.skipif(not os.environ.get('POC9_EXTRACT_BIN'), reason='requires pinned Utopia')
@pytest.mark.parametrize('outcomes,limit,expected', [
    (['a','a','a','ok'], 3, 3),
    (['a','b','ok','b','b','ok'], 2, 5),
    (['unsupported_configuration','ok'], 3, 1)])
def test_stop_page_dispatch_after_final_failures(tmp_path, outcomes, limit, expected):
    from knowledge_atlas.core.openwiki_extraction import extract_native
    from test_openwiki_extraction_quality import bundle, answer, OLD
    wiki, _ = bundle([], control=False)
    wiki['pages'] = []
    pages = {}
    for i in range(len(outcomes)):
        name = f'{i}.md'
        pages['/wiki/'+name] = OLD
        wiki['pages'].append(dict(native_path=name, path='/wiki/', filename=name, content=OLD))
    spy = Scripted(*(answer(OLD) if code=='ok' else ProviderError(code, 'private') for code in outcomes))
    configured = models(tmp_path, spy, consecutive_failures=limit)
    retained = {}
    with pytest.raises(RuntimeError):
        extract_native(wiki, pages, configured, model_profile={'model':'fixture'}, max_workers=1,
                       retain=retained.__setitem__)
    assert len(spy.calls) == expected
    assert sum(k.startswith('extraction-page-') for k in retained) == outcomes[:expected].count('ok')
    assert 'private' not in json.dumps(retained['extraction-stop'])
    spy.outcomes = [{'b':[]}]
    assert configured({'operation':'phrase'}) == {'b':[]}


@pytest.mark.skipif(not os.environ.get('POC9_EXTRACT_BIN'), reason='requires pinned Utopia')
def test_inflight_success_survives_stop(tmp_path):
    from threading import Barrier, Event
    from test_openwiki_extraction_quality import bundle, answer, OLD, OTHER
    from knowledge_atlas.core.openwiki_extraction import extract_native
    wiki, pages = bundle([OLD])
    started, stopped = Barrier(2), Event()
    retained = {}
    def retain(name, value):
        retained[name] = value
        if name == 'extraction-stop':
            stopped.set()
    def structured(request, *_):
        started.wait(timeout=20)
        if OLD in request['messages'][-1]['content']:
            raise ProviderError('unsupported_configuration','private')
        assert stopped.wait(20)
        return answer(OTHER)
    spy = Scripted()
    spy.structured = structured
    configured = models(tmp_path, spy)
    with pytest.raises(RuntimeError):
        extract_native(wiki, pages, configured, model_profile={'model':'fixture'}, max_workers=2, retain=retain)
    good, = [v for k,v in retained.items() if k.startswith('extraction-page-')]
    assert good['parsed']['statements'][0]['quote'] == OTHER


@pytest.mark.parametrize('code,limit', [('unsupported_configuration',3), ('provider_failed',1)])
def test_review_dispatch_stops_after_failure(tmp_path, code, limit):
    spy = Scripted(ProviderError(code,'private'), {'decision':'accept'})
    configured = models(tmp_path, spy, consecutive_failures=limit)
    with pytest.raises(ProviderError):
        configured({'operation':'review_extension','unit':1})
    with pytest.raises(ProviderError, match='stopped'):
        configured({'operation':'review_extension','unit':2})
    assert len(spy.calls) == 1


@pytest.mark.skipif(not os.environ.get('POC9_EXTRACT_BIN'), reason='requires pinned Utopia')
def test_mixed_validation_failures_are_distinct(tmp_path):
    from knowledge_atlas.core.openwiki_extraction import extract_native
    from test_openwiki_extraction_quality import bundle, answer, OLD, OTHER
    wiki, pages = bundle([OLD])
    pages['/wiki/again.md'] = OLD
    wiki['pages'].append(dict(native_path='again.md', path='/wiki/', filename='again.md', content=OLD))
    bad = answer(OTHER)
    bad['s'].append(['bad'])
    spy = Scripted(answer(OTHER), answer(OTHER), bad, bad, answer(OLD))
    with pytest.raises(ValueError, match='quotes'):
        extract_native(wiki, pages, models(tmp_path, spy, consecutive_failures=2), max_workers=1)
    assert len(spy.calls) == 5
