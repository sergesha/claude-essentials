# YAMLGraph 0.6.8 compatibility patch

The official 0.6.8 wheel includes the direct-subgraph registration, OTel config
injection, and child-checkpoint isolation fixes from [issue #474](https://github.com/sheikkinen/yamlgraph/issues/474)
([PR #673](https://github.com/sheikkinen/yamlgraph/pull/673)). It also carries the
[PR #763](https://github.com/sheikkinen/yamlgraph/pull/763) fix for runnable context
in timeout worker threads ([issue #708](https://github.com/sheikkinen/yamlgraph/issues/708)).
Both issues are closed. Lockstep's real timed Python/tool-node compiler path
uses state-only callables and now preserves context natively. The old explicit
config-argument timeout patch and its synthetic wrapper gate are retired; the
capability gate instead executes a genuine timed YAML Python node. The published
reproduction under `docs/upstream/yamlgraph-timeout-context/` passes on unmodified
0.6.8 with or without OTel.

The only remaining patch, `0.6.8-native-join.patch` / `manifest.json`, retains
list-source edges that call LangGraph's all-source barrier, including schema
validation, loop detection, and Mermaid rendering. String-source edges retain OR
semantics. A source list requires unique ordinary nodes, one target, and no
condition or edge type. Lockstep uses passthrough branch-completion nodes as
barrier sources. This is a local extension: the official release still only
allows a string source in `EdgeConfig`.

Startup verifies exact before/after hashes without modifying the installation.
Keep `uv run --no-sync` after installation: a sync/reinstall may restore official
unpatched package bytes, which startup deliberately rejects. Dependency bumps
must revalidate the native capability probe and refresh the patch manifest.
