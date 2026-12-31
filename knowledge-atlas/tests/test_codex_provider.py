"""Provider routing preserves PoC9 stage guidance and independent reuse identity."""
import copy
import pytest
from knowledge_atlas.providers.config import resolve_profile, default_profiles, prepare_request
from knowledge_atlas.providers.base import ProviderError


def test_stage_override_changes_only_selected_profile():
    original = default_profiles()
    changed = copy.deepcopy(original)
    changed['open']['effort'] = 'low'
    assert resolve_profile(original, 'open') != resolve_profile(changed, 'open')
    for stage in ('wiki', 'phrase', 'proposal', 'review_extension', 'grounded_answer'):
        assert resolve_profile(original, stage) == resolve_profile(changed, stage)


@pytest.mark.parametrize('stage', ['phrase', 'proposal', 'review_extension'])
def test_default_alignment_guidance_reaches_provider(stage):
    request = {'operation': stage}
    if stage != 'review_extension':
        request['messages'] = [{'role': 'system', 'content': 'Native instructions'}]
    prepared = prepare_request(request, resolve_profile(default_profiles(), stage))
    text = prepared['guidance'] if stage == 'review_extension' else prepared['messages'][0]['content']
    assert 'sufficient conditions from prerequisites, partial support, permission, actual events' in text
    if stage == 'phrase':
        assert 'negative:' in text and 'positive:' in text
        assert 'initial or repeated choice' in text
        assert 'could hold while the original assertion is false' in text
        assert 'A broader entailed property is allowed' not in text
    else:
        assert 'preserves the whole assertion with the same roles' in text
        assert 'Do not add a type just for wording, negation, tense, modality or argument encoding' in text
        assert 'Never infer a missing sign' in text


def test_changed_guidance_invalidates_reuse():
    original = default_profiles()
    changed = copy.deepcopy(original)
    changed['phrase']['guidance'] += '\nAdditional explicit guidance.'
    assert resolve_profile(original, 'phrase').identity != resolve_profile(changed, 'phrase').identity


def test_unsupported_setting_is_explicit():
    config = default_profiles()
    config['open']['effort'] = 'invented'
    with pytest.raises(ProviderError) as error:
        resolve_profile(config, 'open')
    assert error.value.code == 'unsupported_configuration'


def test_profile_resolution_does_not_probe_host(monkeypatch):
    monkeypatch.setenv('PATH', '')
    assert resolve_profile(default_profiles(), 'open').provider == 'codex'


@pytest.mark.parametrize('invalid', ['missing-stage', 'missing-provider', 'extra-stage'])
def test_supplied_profiles_checked_before_any_provider_invocation(monkeypatch, invalid):
    from knowledge_atlas.core import model_config

    config = default_profiles()
    if invalid == 'missing-stage':
        del config['grounded_answer']
    elif invalid == 'missing-provider':
        del config['grounded_answer']['provider']
    else:
        config['unknown'] = config['wiki'].copy()
    monkeypatch.setattr(model_config, 'provider_for',
                        lambda *_: pytest.fail('provider invoked with invalid stage profiles'))
    with pytest.raises(ProviderError) as error:
        model_config.ConfiguredModels(config=config)
    assert error.value.code == 'unsupported_configuration'


def test_removed_command_transport_cannot_be_selected(tmp_path):
    from knowledge_atlas.core.model_config import ConfiguredModels
    from knowledge_atlas.providers.codex import CodexProvider

    binary, _ = fake_codex(tmp_path)
    with pytest.raises(TypeError, match='command'):
        ConfiguredModels(command=lambda *_: pytest.fail('obsolete command transport invoked'),
                         providers={'codex': CodexProvider(str(binary))}, evidence=tmp_path / 'calls')


def fake_codex(tmp_path, *, failure=False):
    import json
    import sys
    path = tmp_path / 'codex'
    capture = tmp_path / 'captured.json'
    path.write_text('#!' + sys.executable + '\n' + '''import json,sys
from pathlib import Path
if '--version' in sys.argv:
    print('codex fixture 1'); sys.exit(0)
args = sys.argv[1:]
setting = next((value for value in args if value.startswith('model_instructions_file=')), None)
system = Path(json.loads(setting.split('=',1)[1])).read_text() if setting else None
''' + f'Path({str(capture)!r}).write_text(json.dumps({{"args":args,"system":system,"input":sys.stdin.read()}}))\n' +
        ("print(json.dumps({'type':'turn.failed','error':{'message':'fixture transport failure'}}));sys.exit(1)\n" if failure else "print(json.dumps({'type':'item.completed','item':{'type':'agent_message','text':'{\"b\":[]}'}}))\n"))
    path.chmod(0o700)
    return path, capture


def test_codex_reuses_native_message_transport_and_retains_identity(tmp_path):
    import json
    from knowledge_atlas.providers.codex import CodexProvider
    binary, capture = fake_codex(tmp_path)
    provider = CodexProvider(executable=str(binary))
    config = default_profiles(); config['phrase']['guidance'] = ''
    result = provider.structured({'operation': 'phrase', 'messages': [{'role':'system','content':'UPSTREAM SYSTEM'}, {'role':'user','content':'UPSTREAM USER'}]}, resolve_profile(config, 'phrase'), tmp_path / 'evidence')
    assert result == {'raw_response': '{"b":[]}'}
    observed = json.loads(capture.read_text())
    assert observed['system'] == 'UPSTREAM SYSTEM'
    assert observed['input'] == 'UPSTREAM USER'
    identity = json.loads((tmp_path / 'evidence/profile.json').read_text())
    assert identity['cli_version'] == 'codex fixture 1'
    assert identity['adapter_sha256']


def test_codex_failure_retains_evidence_without_retry(tmp_path):
    from knowledge_atlas.providers.codex import CodexProvider
    binary, _ = fake_codex(tmp_path, failure=True)
    provider = CodexProvider(executable=str(binary))
    with pytest.raises(ProviderError) as error:
        provider.structured({'operation':'proposal'}, resolve_profile(default_profiles(), 'proposal'), tmp_path / 'evidence')
    assert error.value.code == 'provider_failed'
    assert 'fixture transport failure' in (tmp_path / 'evidence/stderr.txt').read_text()


def test_configured_models_uses_provider_and_retains_stage_identity(tmp_path):
    import json
    from knowledge_atlas.core.model_config import ConfiguredModels
    from knowledge_atlas.providers.codex import CodexProvider
    binary, capture = fake_codex(tmp_path)
    config = default_profiles(); config['phrase']['guidance'] = ''
    models = ConfiguredModels(config=config, providers={'codex': CodexProvider(str(binary))}, evidence=tmp_path / 'calls')
    profile = models.effective_profile('phrase')
    assert profile['provider'] == 'codex'
    assert profile['cli_version'] == 'codex fixture 1'
    assert models({'operation':'phrase','messages':[{'role':'system','content':'SYSTEM'},{'role':'user','content':'USER'}]}) == {'raw_response':'{"b":[]}'}
    assert json.loads(capture.read_text())['system'] == 'SYSTEM'


def test_configured_models_default_to_shipped_stages_and_freeze_cli_identity(tmp_path):
    from knowledge_atlas.core.model_config import ConfiguredModels
    from knowledge_atlas.providers.codex import CodexProvider
    binary, _ = fake_codex(tmp_path)
    models = ConfiguredModels(providers={'codex': CodexProvider(str(binary))}, evidence=tmp_path / 'calls')
    assert models.config == default_profiles()
    assert not hasattr(models, 'wiki_argv')
    binary.write_text(binary.read_text().replace('codex fixture 1', 'codex fixture 2'))
    with pytest.raises(ProviderError) as error:
        models({'operation':'phrase','messages':[{'role':'system','content':'SYSTEM'},{'role':'user','content':'USER'}]})
    assert error.value.code == 'provider_identity_changed'


@pytest.mark.parametrize('final, expected', [
    ('{"status":"blocked","summary":"private reason"}', 'blocked'),
    ('{"status":"blocked"}', 'invalid_provider_response'),
    ('not JSON', 'invalid_provider_response'), ('', 'invalid_provider_response'),
])
def test_wiki_final_is_distinct_from_transport(tmp_path, final, expected):
    import asyncio
    import json
    from knowledge_atlas.providers.codex import CodexProvider
    binary, _ = fake_codex(tmp_path)
    event = {'type': 'item.completed', 'item': {'type': 'agent_message', 'text': final}}
    binary.write_text(binary.read_text().rsplit('print(json.dumps(', 1)[0] +
                      f'print({json.dumps(event)!r})\n' + 'print(\'{"type":"turn.completed"}\')\n')
    request = dict(workspace=str(tmp_path), native_dist='fixture', mcp={'command':'unused', 'args':[]})
    try:
        answer = asyncio.run(CodexProvider(str(binary)).wiki(
            request, resolve_profile(default_profiles(), 'wiki'), tmp_path/'call'))
    except ProviderError as error:
        assert error.code == expected
    else:
        assert answer['status'] == expected == 'blocked'
