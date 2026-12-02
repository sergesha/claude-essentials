import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]

class LauncherTests(unittest.TestCase):
    def run_launcher(self, mode='shared', fail_pull=False, cached=False, lookup_fails=False, ref=None, shell="bash",
                     container_per_session="1", scenario="", namespace="same-namespace", host="linux/arm64",
                     cached_platform="linux/arm64", extra_env=None):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            bin = root / 'bin'; bin.mkdir()
            work = root / 'cache/redis-memory-mcp'; work.mkdir(parents=True)
            (work / '.installed-ref').write_text('redis-memory-mcp-v0.12.0\n')
            (work / 'docker-compose.yaml').write_text((ROOT / 'docker-compose.yaml').read_text())
            (work / 'docker-compose.local.yaml').write_text('services: {}\n')
            key = work / '.broker-key'
            key.write_text('a' * 64)
            key.chmod(0o600)
            log = root / 'calls'
            stub = '#!' + sys.executable + '\n' + '''import json,os,sys
from pathlib import Path
a=sys.argv[1:]
with open(os.environ['CALLS'],'a') as f:f.write(json.dumps([Path(sys.argv[0]).name,*a])+'\\n')
if Path(sys.argv[0]).name=='curl':
 if 'https://api.github.com/repos/sergesha/claude-essentials/releases' in a:
  if os.environ['LOOKUP_FAIL']=='1':sys.exit(22)
  print('[{"tag_name": "redis-memory-mcp-v0.12.0"}]')
 elif '-o' in a:Path(a[a.index('-o')+1]).write_text('services: {}\\n')
else:
 if a[0]=='version':
  if os.environ['SCENARIO']=='podman':sys.exit(1)
  print(os.environ['HOST_PLATFORM'])
 if a[0]=='info':
  print(os.environ['HOST_PLATFORM'])
 if a[:2]==['image','inspect'] and '--format' in a:
  template=a[a.index('--format')+1]
  if 'stdio-broker' in template:
   print('1' if os.environ['SCENARIO']=='unsupported' else '2')
  elif '.Architecture' in template:
   calls=[json.loads(line) for line in Path(os.environ['CALLS']).read_text().splitlines()]
   pulled=any(call[:2]==['docker','pull'] and call[-1]==a[-1] for call in calls)
   if pulled:
    print(os.environ['CACHED_PLATFORM'] if os.environ['SCENARIO']=='wrong-after-pull' else os.environ['HOST_PLATFORM'])
   elif os.environ['CACHED']=='1':print(os.environ['CACHED_PLATFORM'])
   else:sys.exit(1)
  else:print('ghcr.io/sergesha/redis-memory-mcp@sha256:'+'a'*64)
 if a[0]=='compose' and 'config' in a:
  override=Path(a[a.index('config')-1]).read_text()
  assert override.count('platform: ${DOCKER_DEFAULT_PLATFORM:')==2
  assert 'image: ${REDIS_MEMORY_EMBEDDINGS_IMAGE:' in override
  print('redis/redis-stack-server:latest')
  print('ghcr.io/sergesha/redis-memory-embeddings:0.12.0')
 if a[0]=='pull' and os.environ['FAIL_PULL']=='1':sys.exit(1)
 state=Path(os.environ['CALLS']).with_name('broker')
 if a[:2]==['container','inspect']:
  if not state.exists():sys.exit(1)
  print(state.read_text())
 if a[0]=='run' and '-d' in a:
  identity=a[a.index('--label')+1].split('=',1)[1]
  if os.environ['SCENARIO']=='mismatch':identity='b'*64
  reference=a[-5]
  if os.environ['SCENARIO']=='legacy-reference':
   reference='ghcr.io/sergesha/redis-memory-mcp@'+reference.split('@')[1]
  state.write_text('c'*64+' '+reference+' '+identity+' true')
  if os.environ['SCENARIO']=='race':sys.exit(125)
 if a[0]=='exec' and a[-1]=='backend-lease':
  print('locked', flush=True)
  sys.stdin.buffer.read(1)
 if a[0]=='exec' and a[-1]=='ready' and os.environ['SCENARIO']=='expired':
  expiry=state.with_name('expired')
  if not expiry.exists():
   expiry.touch()
   state.unlink()
   sys.exit(1)
'''
            for command in ['curl', 'docker']:
                p=bin/command;p.write_text(stub);p.chmod(0o755)
            env={**os.environ,'PATH':str(bin)+os.pathsep+os.environ['PATH'], 'XDG_CACHE_HOME':str(root/'cache'),
                 'CALLS':str(log),'LOOKUP_FAIL':str(int(lookup_fails)),'CACHED':str(int(cached)),
                 'FAIL_PULL':str(int(fail_pull)),'REDIS_MEMORY_MCP_MODE':mode,
                 'REDIS_URL':'redis://example:6379/0','EMBED_URL':'http://example:8082',
                 'NAMESPACE':namespace,'CHUNK_MAX_TOKENS':'256','EMBED_DIMENSION':'256',
                 'SCENARIO':scenario,
                 'HOST_PLATFORM':host, 'CACHED_PLATFORM':cached_platform}
            env.pop("REDIS_MEMORY_MCP_REUSE_PROCESS", None)
            env.pop("REDIS_MEMORY_MCP_CONTAINER_PER_SESSION", None)
            if container_per_session is not None:
                env["REDIS_MEMORY_MCP_CONTAINER_PER_SESSION"] = container_per_session
            env.update(extra_env or {})
            env.pop('REDIS_MEMORY_MCP_REF',None)
            if ref is not None:env['REDIS_MEMORY_MCP_REF']=ref
            result=subprocess.run([shell,str(ROOT/'start.sh')],env=env,capture_output=True,text=True,timeout=25)
            calls=[json.loads(l) for l in log.read_text().splitlines()] if log.exists() else []
            return result,calls

    def test_system_bash_handles_empty_optional_arrays(self):
        result,_=self.run_launcher(shell='/bin/bash')
        self.assertEqual(result.returncode,0,result.stderr)

    def test_shared_pulls_and_runs_without_build_or_infrastructure(self):
        result,calls=self.run_launcher()
        self.assertEqual(result.returncode,0,result.stderr)
        docker=[c[1:] for c in calls if c[0]=='docker']
        self.assertIn(['pull','--platform','linux/arm64','ghcr.io/sergesha/redis-memory-mcp:0.12.0'],docker)
        self.assertFalse(any(c[0] in ['build','compose'] for c in docker))
        run=next(c for c in docker if c[0]=='run')
        self.assertEqual(run[-1],'ghcr.io/sergesha/redis-memory-mcp:0.12.0@sha256:'+'a'*64)
        self.assertIn('NAMESPACE',run)
        self.assertNotIn('same-namespace',run)

    def test_dedicated_keeps_override_and_never_builds(self):
        result,calls=self.run_launcher(mode='dedicated')
        self.assertEqual(result.returncode,0,result.stderr)
        compose=[c for c in calls if c[:2]==['docker','compose']]
        self.assertTrue(compose)
        self.assertTrue(all(any(x.endswith('/docker-compose.local.yaml') for x in c) for c in compose))
        self.assertTrue(any('--no-build' in c for c in compose))
        self.assertFalse(any('--build' in c for c in calls))

    def test_wrong_architecture_cache_is_repulled_for_the_engine(self):
        result, calls = self.run_launcher(mode="dedicated", cached=True, cached_platform="linux/amd64")
        self.assertEqual(result.returncode, 0, result.stderr)
        pulls = [call for call in calls if call[:2] == ["docker", "pull"]]
        self.assertEqual({call[-1] for call in pulls}, {
            "redis/redis-stack-server:latest",
            "ghcr.io/sergesha/redis-memory-mcp:0.12.0",
            "ghcr.io/sergesha/redis-memory-embeddings:0.12.0",
        })
        self.assertTrue(all(call[2:4] == ["--platform", "linux/arm64"] for call in pulls))

    def test_wrong_platform_after_pull_does_not_run(self):
        result, calls = self.run_launcher(cached=True, cached_platform="linux/amd64", scenario="wrong-after-pull")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("expected linux/arm64", result.stderr)
        self.assertFalse(any(call[:2] == ["docker", "run"] for call in calls))

    def test_podman_host_fallback_selects_native_amd64(self):
        result, calls = self.run_launcher(scenario="podman", host="linux/amd64", cached_platform="linux/amd64")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(any(call[:2] == ["docker", "info"] for call in calls))
        run, = (call for call in calls if call[:2] == ["docker", "run"])
        self.assertEqual(run[run.index("--platform") + 1], "linux/amd64")

    def test_pull_failure_aborts_without_source_fallback(self):
        result,calls=self.run_launcher(fail_pull=True)
        self.assertNotEqual(result.returncode,0)
        self.assertFalse(any(c[:2]==['docker','run'] for c in calls))
        self.assertFalse(any(c[:2]==['docker','build'] for c in calls))

    def test_offline_cached_release_runs(self):
        result,calls=self.run_launcher(cached=True,lookup_fails=True)
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertFalse(any(c[:2]==['docker','pull'] for c in calls))

    def test_development_ref_requires_explicit_development_build(self):
        result,calls=self.run_launcher(ref='main')
        self.assertNotEqual(result.returncode,0)
        self.assertIn('docker-compose.build.yaml',result.stderr)
        self.assertFalse(any(c[0]=='docker' for c in calls))

    def test_reuse_keeps_independent_private_stdio_and_current_environment(self):
        for scenario in ("", "race", "legacy-reference"):
            with self.subTest(scenario=scenario):
                result, calls = self.run_launcher(container_per_session="0", scenario=scenario, shell="/bin/bash")
                self.assertEqual(result.returncode, 0, result.stderr)
                docker = [call[1:] for call in calls if call[0] == "docker"]
                run, = (call for call in docker if call[0] == "run")
                self.assertEqual(run[-4:], ["python", "-m", "stdio_broker", "serve"])
                self.assertEqual(run[-5], "ghcr.io/sergesha/redis-memory-mcp:0.12.0@sha256:" + "a" * 64)
                attach, = (call for call in docker if call[-1] == "attach")
                for name in ("REDIS_URL", "EMBED_URL", "EMBED_SOCKET", "NAMESPACE", "INDEX_NAME",
                             "CHUNK_MAX_TOKENS", "EMBED_DIMENSION"):
                    self.assertNotIn(name, run)
                    self.assertIn(name, attach)
                self.assertEqual(attach[:2], ["exec", "-i"])
                self.assertEqual(attach[-5:], ["c" * 64, "python", "-m", "stdio_broker", "attach"])
                self.assertNotIn("-p", run)
                self.assertNotIn("same-namespace", run)
                self.assertFalse(any(call[:2] == ["rm", "-f"] for call in docker))
                self.assertEqual(result.stdout, "")

    def test_reuse_refuses_foreign_broker_and_older_image(self):
        for scenario in ("mismatch", "unsupported"):
            with self.subTest(scenario=scenario):
                result, calls = self.run_launcher(container_per_session="0", scenario=scenario)
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse(any(call[:2] == ["docker", "exec"] for call in calls))

    def test_expired_broker_retries_before_forwarding_stdio(self):
        result, calls = self.run_launcher(container_per_session="0", scenario="expired")
        self.assertEqual(result.returncode, 0, result.stderr)
        docker = [call[1:] for call in calls if call[0] == "docker"]
        self.assertEqual(sum(call[0] == "run" for call in docker), 2)
        self.assertEqual([call[-1] for call in docker if call[0] == "exec"], ["ready", "ready", "attach"])

    def test_default_slot_and_container_profile_separate_session_settings(self):
        def identity(namespace, extra_env=None):
            result, calls = self.run_launcher(container_per_session=None, namespace=namespace, extra_env=extra_env)
            self.assertEqual(result.returncode, 0, result.stderr)
            run, = (call for call in calls if call[:2] == ["docker", "run"])
            self.assertNotIn("private-credential", str(calls) + result.stderr)
            return run[run.index("--name") + 1], run[run.index("--label") + 1]

        baseline = identity("one")
        self.assertEqual(baseline, identity("two", {
            "REDIS_URL": "redis://user:private-credential@example:6379/1",
            "EMBED_URL": "http://elsewhere", "INDEX_NAME": "idx:two",
            "EMBED_DIMENSION": "128", "CHUNK_MAX_TOKENS": "64",
            "DOCKER_CONTEXT": "same-engine-alias",
        }))
        mounted = identity("one", {"REDIS_MEMORY_MCP_SOCKET_DIR": "/private/sockets"})
        self.assertEqual(baseline[0], mounted[0])
        self.assertNotEqual(baseline[1], mounted[1])

    def test_plugin_configuration_forwards_the_new_and_legacy_options(self):
        manifest = json.loads((ROOT / ".claude-plugin/plugin.json").read_text())
        self.assertEqual(manifest["userConfig"]["container_per_session"]["default"], "")
        self.assertIn("reuse_process", manifest["userConfig"])
        claude = json.loads((ROOT / ".mcp.json").read_text())["mcpServers"]["redis-memory-mcp"]
        codex = json.loads((ROOT / ".codex-plugin/mcp.json").read_text())["mcpServers"]["redis-memory-mcp"]
        for key, option in (
            ("REDIS_MEMORY_MCP_CONTAINER_PER_SESSION", "${user_config.container_per_session}"),
            ("REDIS_MEMORY_MCP_REUSE_PROCESS", "${user_config.reuse_process}"),
        ):
            self.assertEqual(claude["env"][key], option)
            self.assertIn(key, codex["env_vars"])

    def test_legacy_reuse_is_only_used_when_the_new_option_is_empty(self):
        for container_per_session, reuse, uses_separate_container in (
            (None, "0", True),
            ("", "0", True),
            (None, "1", False),
            ("1", "1", True),
            ("0", "0", False),
        ):
            with self.subTest(container_per_session=container_per_session, reuse=reuse):
                result, calls = self.run_launcher(
                    container_per_session=container_per_session,
                    extra_env={"REDIS_MEMORY_MCP_REUSE_PROCESS": reuse},
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                run, = (call for call in calls if call[:2] == ["docker", "run"])
                self.assertEqual("-i" in run, uses_separate_container)
                self.assertEqual(any(call[-1] == "attach" for call in calls), not uses_separate_container)

    def test_invalid_container_setting_fails_before_using_the_engine(self):
        result, calls = self.run_launcher(
            container_per_session="yes",
            extra_env={"REDIS_MEMORY_MCP_REUSE_PROCESS": "0"},
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("REDIS_MEMORY_MCP_CONTAINER_PER_SESSION expects 0 or 1", result.stderr)
        self.assertFalse(any(call[0] == "docker" for call in calls))

    def test_dedicated_default_acquires_lease_before_compose(self):
        result, calls = self.run_launcher(mode="dedicated", container_per_session=None)
        self.assertEqual(result.returncode, 0, result.stderr)
        lease, = (i for i, call in enumerate(calls) if call[-1] == "backend-lease")
        compose = [i for i, call in enumerate(calls) if call[:2] == ["docker", "compose"]]
        self.assertTrue(compose)
        self.assertLess(lease, min(compose))

    def test_incompatible_dedicated_launch_fails_before_backend_changes(self):
        for scenario in ("mismatch", "unsupported"):
            result, calls = self.run_launcher(mode="dedicated", container_per_session=None, scenario=scenario)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("REDIS_MEMORY_MCP_CONTAINER_PER_SESSION=1", result.stderr)
            self.assertFalse(any(call[:2] == ["docker", "compose"] for call in calls))

if __name__=='__main__':unittest.main()
