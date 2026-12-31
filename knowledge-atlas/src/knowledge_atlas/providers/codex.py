"""Thin provider wrapper around the retained PoC9 Codex transports."""
import asyncio
import errno
from dataclasses import asdict
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

from ..contracts import JsonObject, StageProfile
from ..runtime import _assets
from .. import wiki_mcp, openwiki_mcp
from .base import ProviderError
from .config import prepare_request


def _launch_error(error: OSError, message: str) -> ProviderError:
    transient = error.errno in (errno.EAGAIN, errno.ENOMEM)
    return ProviderError('provider_unavailable', message, delivery='unsent',
                         transient=transient, systemic=not transient)


class CodexProvider:
    def __init__(self, executable: str = 'codex'):
        self.executable = executable

    def identity(self, profile: StageProfile, stage: str) -> JsonObject:
        if profile.provider != 'codex':
            raise ProviderError('unsupported_configuration', 'Codex requires a Codex stage profile')
        adapter = _assets() / ('wiki-agent-codex.py' if stage == 'wiki' else 'relation-model-codex.py')
        try:
            version = subprocess.run([self.executable, '--version'], capture_output=True, text=True, check=True).stdout.strip()
        except OSError as error:
            raise _launch_error(error, 'Codex CLI is unavailable') from error
        except subprocess.SubprocessError as error:
            raise ProviderError('provider_unavailable', 'Codex CLI is unavailable') from error
        adapter_bytes = adapter.read_bytes()
        if stage == 'wiki':
            adapter_bytes += (_assets() / 'wiki-instructions.txt').read_bytes()
            adapter_bytes += Path(wiki_mcp.__file__).read_bytes()
            adapter_bytes += (_assets() / 'openwiki-instructions.txt').read_bytes()
            adapter_bytes += Path(openwiki_mcp.__file__).read_bytes()
        execution = {'cli_version': version, 'adapter_sha256': hashlib.sha256(adapter_bytes).hexdigest()}
        expected = profile.identity.get('execution_identity')
        if expected is not None and expected != execution:
            raise ProviderError('provider_identity_changed', 'Codex identity changed after stage profile was frozen')
        return {**asdict(profile), **execution}

    def _run(self, request: JsonObject, profile: StageProfile, evidence: Path, stage: str) -> JsonObject:
        evidence = Path(evidence)
        evidence.mkdir(parents=True, exist_ok=False)
        (evidence / 'profile.json').write_text(json.dumps(asdict(profile), indent=2))
        try:
            identity = self.identity(profile, stage)
        except ProviderError as error:
            (evidence / 'error.json').write_text(json.dumps({'code': error.code, 'message': str(error)}))
            raise
        (evidence / 'profile.json').write_text(json.dumps(identity, indent=2))
        prepared = prepare_request(request, profile)
        (evidence / 'request.json').write_text(json.dumps(prepared, ensure_ascii=False, indent=2))
        adapter = _assets() / ('wiki-agent-codex.py' if stage == 'wiki' else 'relation-model-codex.py')
        command = [sys.executable, str(adapter), '--model', profile.model, '--effort', profile.effort]
        environment = {**os.environ, 'KNOWLEDGE_ATLAS_CODEX': self.executable}
        # Native credentials remain in the CLI's environment/configuration. Do not serialize it.
        try:
            with (evidence / 'stdout.txt').open('w') as output, (evidence / 'stderr.txt').open('w') as errors:
                try:
                    process = subprocess.Popen(command, stdin=subprocess.PIPE, text=True,
                                               stdout=output, stderr=errors, env=environment)
                except OSError as error:
                    raise _launch_error(error, 'Cannot launch Codex transport') from error
                with process:
                    try:
                        process.communicate(json.dumps(prepared, ensure_ascii=False))
                    except OSError as error:
                        # The CLI may already have handed off work. Never infer non-delivery.
                        transient = isinstance(error, TimeoutError) and stage != 'wiki'
                        raise ProviderError('provider_failed', 'Codex delivery unknown',
                                            transient=transient) from error
        except OSError as error:
            raise ProviderError('provider_unavailable', 'Cannot start retained Codex transport',
                                systemic=True) from error
        if process.returncode:
            raise ProviderError('provider_failed', f'Codex transport failed; evidence: {evidence}')
        try:
            response = json.loads((evidence / 'stdout.txt').read_text())
            if not isinstance(response, dict):
                raise ValueError('object required')
            if stage == 'wiki' and response.get('status') == 'invalid':
                raise ProviderError('invalid_provider_response', 'Missing or invalid Wiki author completion')
            return response
        except ValueError as error:
            raise ProviderError('invalid_provider_response', f'Codex returned invalid JSON; evidence: {evidence}') from error

    def structured(self, request: JsonObject, profile: StageProfile, evidence: Path) -> JsonObject:
        return self._run(request, profile, evidence, request.get('operation', 'open'))

    async def wiki(self, request: JsonObject, profile: StageProfile, evidence: Path) -> JsonObject:
        return await asyncio.to_thread(self._run, request, profile, evidence, 'wiki')
