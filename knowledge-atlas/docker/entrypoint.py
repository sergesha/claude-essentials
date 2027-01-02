#!/usr/bin/env python3
"""Supervise the existing local Atlas components inside one container."""
import base64
from contextlib import ExitStack
import fcntl
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shutil
import signal
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.request
from urllib.parse import quote, urlsplit

from knowledge_atlas.packaged_runtime import check_packaged_runtime, seed_packaged_runtime
from knowledge_atlas.http_api import write_private
from knowledge_atlas.client import AtlasClient
from knowledge_atlas.contracts import AtlasError
from knowledge_atlas.launcher import service_context
from knowledge_atlas.operations import (SERVICE_STARTUP_SECONDS, check_service_storage,
                                        initialize_service_storage, read_registry, require_startup_time,
                                        retry_startup_registry)
from knowledge_atlas.storage import check_graph_state, directory_lock
from knowledge_atlas.providers.base import ProviderError
from knowledge_atlas.providers.config import default_profiles, resolve_profiles

PACKAGE = Path(__file__).resolve().parents[1]


class Supervisor:
    def __init__(self, logs):
        self.logs = Path(logs)
        self.logs.mkdir(parents=True, exist_ok=True)
        self.children = []
        self.streams = []

    def launch(self, name, argv, env=None):
        stream = (self.logs / (name + '.log')).open('ab')
        self.streams.append(stream)
        process = subprocess.Popen(list(map(str, argv)), env=env, stdout=stream,
                                   stderr=subprocess.STDOUT, start_new_session=True)
        self.children.append((name, process))
        return process

    def check(self):
        for name, process in self.children:
            if process.poll() is not None:
                raise RuntimeError(f'{name} exited {process.returncode}; inspect {self.logs}')

    def ready(self, process, endpoint, timeout=90):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.check()
            try:
                with urllib.request.urlopen(endpoint, timeout=min(1, max(0, deadline - time.monotonic()))):
                    if time.monotonic() < deadline:
                        return
                    break
            except OSError:
                time.sleep(.2)
        raise RuntimeError(f'readiness timeout: {endpoint}; inspect {self.logs}')

    def ready_vectorlink(self, start, deadline):
        # TerminusDB's HTTP health excludes the embedded indexer. The pinned
        # runtime emits this marker after it installs the VectorLink engine.
        log = self.logs / 'graph.log'
        with log.open('rb') as current:
            while time.monotonic() < deadline:
                self.check()
                current.seek(start)
                if b'[vectorlink] embedded engine initialized |' in current.read():
                    if time.monotonic() < deadline:
                        return
                    break
                time.sleep(.2)
        raise RuntimeError(f'VectorLink readiness timeout; inspect {log}')

    def close(self):
        for _, process in reversed(self.children):
            if process.poll() is None:
                os.killpg(process.pid, signal.SIGTERM)
        for _, process in reversed(self.children):
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait()
        for stream in self.streams:
            stream.close()


def needs_graph_init(state):
    return check_graph_state(state)


def roots():
    return (Path(os.environ.get('ATLAS_RUNTIME_ROOT', '/runtime')),
            Path(os.environ.get('ATLAS_DATA_ROOT', '/data')))


SEED = Path('/opt/atlas-seed')
PROVIDERS = {'codex': '@openai/codex', 'claude': '@anthropic-ai/claude-code'}
PROVIDER_ARCHITECTURES = {'x86_64': 'x64', 'aarch64': 'arm64'}
NPM_REGISTRY = 'registry.npmjs.org'
VERSION = r'[0-9]+\.[0-9]+\.[0-9]+(?:-[0-9A-Za-z]+(?:[.-][0-9A-Za-z]+)*)?'


def provider_version(name):
    requested = os.environ.get(f'ATLAS_{name.upper()}_VERSION') or 'latest'
    if requested != 'latest' and not re.fullmatch(VERSION, requested):
        raise ValueError(f'ATLAS_{name.upper()}_VERSION must be latest or an exact CLI version')
    return requested


def npm_version(package, version):
    url = f'https://{NPM_REGISTRY}/{quote(package, safe="@")}/{version}'
    with urllib.request.urlopen(url, timeout=30) as response:
        metadata = json.load(response)
    actual = metadata.get('version', '')
    if (metadata.get('name') != package or not re.fullmatch(VERSION, actual)
            or (version != 'latest' and version != actual)):
        raise ValueError(f'npm returned unexpected package metadata for {package}@{version}')
    return metadata


def resolve_provider(name, requested):
    machine = platform.machine()
    if sys.platform != 'linux' or machine not in PROVIDER_ARCHITECTURES:
        raise RuntimeError(f'Unsupported Docker platform for {name}: {sys.platform}/{machine}')
    package = PROVIDERS[name]
    arch = PROVIDER_ARCHITECTURES[machine]
    native_name = f'{package}-linux-{arch}'
    metadata = npm_version(package, requested)
    version = metadata['version']
    dependency = metadata.get('optionalDependencies', {}).get(native_name, '')
    # Codex publishes Linux builds as npm aliases of its platform-suffixed releases.
    if name == 'codex' and dependency == f'npm:{package}@{version}-linux-{arch}':
        artifact = npm_version(package, f'{version}-linux-{arch}')
    elif dependency == version:
        artifact = npm_version(native_name, version)
    else:
        raise ValueError(f'{name} {version} does not advertise a supported native Linux {arch} package')
    executable = (Path('package/vendor') / f'{machine}-unknown-linux-musl' / 'bin/codex'
                  if name == 'codex' else Path('package/claude'))
    return version, artifact['dist'], executable


def install_provider(artifact, name, staging):
    url = artifact['tarball']
    address = urlsplit(url)
    if address.scheme != 'https' or address.netloc != NPM_REGISTRY:
        raise ValueError(f'{name} archive must use the official npm registry over HTTPS')
    archive = staging / 'provider.tgz'
    with urllib.request.urlopen(url, timeout=60) as response, archive.open('wb') as output:
        shutil.copyfileobj(response, output)
    with archive.open('rb') as stream:
        integrity = 'sha512-' + base64.b64encode(hashlib.file_digest(stream, 'sha512').digest()).decode('ascii')
    if integrity != artifact['integrity']:
        raise ValueError(f'{name} package failed its registry integrity check')
    with tarfile.open(archive, 'r:gz') as package:
        package.extractall(staging, filter='data')
    archive.unlink()


def ensure_provider(runtime, name, *, refresh=False):
    """Install on first use and activate each verified replacement atomically."""
    if not isinstance(name, str) or name not in PROVIDERS:
        raise ValueError('unsupported provider; choose codex or claude')
    requested = provider_version(name)
    providers = runtime / 'providers'
    providers.mkdir(exist_ok=True)
    prefix = providers / name
    link = prefix / 'node_modules/.bin' / name
    with (providers / (name + '.lock')).open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if link.is_file() and (not refresh or requested != 'latest'):
            try:
                verify_provider(link, name, requested)
                return link
            except RuntimeError:
                if not refresh:
                    raise
        version, artifact, executable = resolve_provider(name, requested)
        if link.is_file() and refresh and requested == 'latest':
            try:
                verify_provider(link, name, version)
                return link
            except RuntimeError:
                pass
        installs = prefix / 'versions'
        installs.mkdir(parents=True, exist_ok=True)
        release = installs / version
        with tempfile.TemporaryDirectory(dir=installs) as temporary:
            stage = Path(temporary)
            if not release.exists():
                package = stage / 'install'
                package.mkdir()
                install_provider(artifact, name, package)
                verify_provider(package / executable, name, version)
                package.rename(release)
            else:
                verify_provider(release / executable, name, version)
            link.parent.mkdir(parents=True, exist_ok=True)
            next_link = stage / 'active'
            next_link.symlink_to(os.path.relpath(release / executable, link.parent))
            next_link.replace(link)
        return link


def verify_provider(path, name, requested):
    instruction = f'{name} requires {requested}; run prepare for first install or providers update {name}'
    try:
        output = subprocess.check_output([path, '--version'], text=True, timeout=30)
    except (OSError, subprocess.SubprocessError) as error:
        raise RuntimeError(instruction) from error
    version = next((token for token in output.split() if re.fullmatch(VERSION, token)), None)
    if version is None or requested not in ('latest', version):
        raise RuntimeError(instruction)
    return version


def update_providers(runtime, data, requested):
    try:
        with directory_lock(data, blocking=False):
            check_packaged_runtime(SEED, runtime)
            profiles = read_profiles(data / 'profiles.json')
            names = requested or sorted({profile['provider'] for profile in profiles.values()})
            for name in names:
                path = ensure_provider(runtime, name, refresh=True)
                print(f'{name} {verify_provider(path, name, provider_version(name))}', flush=True)
    except BlockingIOError as error:
        raise RuntimeError('stop the Atlas service before updating its provider CLIs') from error


def read_profiles(path):
    try:
        profiles = json.loads(path.read_text())
    except FileNotFoundError:
        if path.is_symlink():
            raise ValueError('profiles.json points to a missing file')
        profiles = default_profiles()
    try:
        resolve_profiles(profiles)
    except ProviderError as error:
        raise ValueError(f'profiles.json contains invalid stage profiles: {error}') from error
    return profiles


def start():
    runtime, data = roots()
    with ExitStack() as startup:
        try:
            startup.enter_context(directory_lock(data, blocking=False))
        except BlockingIOError as error:
            raise RuntimeError('another container is already supervising this data directory') from error
        start_components(runtime, data)


def start_components(runtime, data):
    profiles = read_profiles(data / 'profiles.json')
    config = {'service_root': str(data / 'service'), 'runtime': {'runtime_root': str(runtime)},
              'configuration': {'project_data_root': str(data), 'profiles': profiles, 'graph': {'url': 'http://127.0.0.1:9403'}}}
    service = service_context(config)
    def check_deployment_storage():
        check_service_storage(service)
        if needs_graph_init(data / 'graph'):
            endpoint = config['configuration']['graph']['url']
            with read_registry(service) as db:
                if db is not None and db.execute('SELECT 1 FROM projection_owners WHERE endpoint=? LIMIT 1',
                                                 (endpoint,)).fetchone():
                    raise ValueError('managed graph storage is missing or incomplete for a retained projection')

    preflight_deadline = time.monotonic() + SERVICE_STARTUP_SECONDS
    retry_startup_registry(preflight_deadline, check_deployment_storage)
    retained_config = data / 'service-config.json'
    if retained_config.is_symlink():
        raise ValueError('unsupported retained service configuration')
    if retained_config.exists():
        try:
            retained = service_context(json.loads(retained_config.read_text()))
            if retained.service_root != service.service_root:
                raise ValueError('different service root')
        except (AtlasError, ValueError, KeyError, TypeError) as error:
            raise ValueError('unsupported retained service configuration') from error
    if not (service.service_root / 'operations.sqlite3').exists():
        for entry in data.iterdir():
            if entry.name in ('profiles.json', 'service'):
                continue
            if entry.is_symlink() or not entry.is_dir() or any(entry.iterdir()):
                raise ValueError('unsupported deployment state without its service registry')
    check_packaged_runtime(SEED, runtime)
    for name in sorted({profile['provider'] for profile in profiles.values()}):
        verify_provider(runtime / 'providers' / name / 'node_modules/.bin' / name, name, provider_version(name))
    retry_startup_registry(preflight_deadline, initialize_service_storage, service)
    write_private(data / 'service-config.json', json.dumps(config))
    python = runtime / 'python/bin/python'
    profile = PACKAGE / 'runtime/embedding-profile.json'
    env = {**os.environ, 'PYTHONPATH': str(PACKAGE / 'src'),
           'KNOWLEDGE_ATLAS_GRAPH_KEY_FILE': str(data / 'graph/admin.key'),
           'EMBED_MODEL_PATH': str(runtime / 'model'), 'EMBED_PORT': '9401'}
    supervisor = Supervisor(data / 'logs')
    def stop(*_):
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    try:
        raw = supervisor.launch('gemma', [python, PACKAGE / 'runtime/gemma-service.py'], env)
        supervisor.ready(raw, 'http://127.0.0.1:9401/health')
        bridge = supervisor.launch('bridge', [python, PACKAGE / 'runtime/embedding-provider.py',
            '--profile', profile, '--cache', service.service_root / 'vectors', '--endpoint', 'http://127.0.0.1:9401', '--port', '9402'], env)
        supervisor.ready(bridge, 'http://127.0.0.1:9402/stats')
        graph = [python, PACKAGE / 'runtime/native-runtime.py', '--runtime', runtime,
                 '--state', data / 'graph', '--profile', profile, '--tokenizer', runtime / 'model/tokenizer.json',
                 '--provider', 'http://127.0.0.1:9402', '--port', '9403']
        if needs_graph_init(data / 'graph'):
            init = supervisor.launch('graph-init', graph + ['init'], env)
            if init.wait(timeout=90):
                raise RuntimeError('graph-init failed; inspect logs')
            supervisor.children = [(n, p) for n, p in supervisor.children if p is not init]
        graph_log = supervisor.logs / 'graph.log'
        graph_log_start = graph_log.stat().st_size if graph_log.exists() else 0
        graph_deadline = time.monotonic() + 90
        graph_process = supervisor.launch('graph', graph + ['serve'], env)
        supervisor.ready(graph_process, 'http://127.0.0.1:9403/api/v1/health', require_startup_time(graph_deadline))
        supervisor.ready_vectorlink(graph_log_start, graph_deadline)
        deadline = time.monotonic() + 30
        supervisor.launch('service', [sys.executable, '-m', 'knowledge_atlas.cli', 'serve',
                                    '--config', data / 'service-config.json', '--startup-deadline', str(deadline)], env)
        while True:
            supervisor.check()
            require_startup_time(deadline)
            try:
                client = AtlasClient(data / 'service')
                client.request('/v1/status', timeout=min(1, require_startup_time(deadline)))
            except Exception:
                time.sleep(min(.2, require_startup_time(deadline)))
            else:
                supervisor.check()
                require_startup_time(deadline)
                break
        print('Knowledge Atlas ready', flush=True)
        while True:
            supervisor.check()
            time.sleep(.5)
    except KeyboardInterrupt:
        pass
    finally:
        supervisor.close()


def main():
    os.umask(0o077)
    args = sys.argv[1:] or ['start']
    if args == ['start']:
        start()
    elif args == ['prepare']:
        runtime, data = roots()
        profiles = read_profiles(data / 'profiles.json')
        identity = seed_packaged_runtime(SEED, runtime)
        for name in sorted({p['provider'] for p in profiles.values()}):
            ensure_provider(runtime, name)
        print(identity)
    elif args[:2] == ['providers', 'update'] and (len(args) == 2 or (len(args) == 3 and args[2] in PROVIDERS)):
        update_providers(*roots(), args[2:])
    elif args[0] == 'exec' and len(args) > 1:
        if args[1] in PROVIDERS:
            runtime, _ = roots()
            check_packaged_runtime(SEED, runtime)
            binary = ensure_provider(runtime, args[1])
            os.execv(binary, args[1:])
        os.execvp(args[1], args[1:])
    else:
        raise SystemExit('usage: entrypoint.py [start|prepare|providers update [codex|claude]|exec COMMAND ...]')


if __name__ == '__main__':
    main()
