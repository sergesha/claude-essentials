# Native model providers

The provider seam retains two responsibilities: configured host-native
OpenWiki Code Brain authoring, and unchanged structured Utopia/admission
calls. `runtime/wiki-agent-codex.py`, `runtime/relation-model-codex.py`
and `runtime/model-profiles.json` preserve explicit provider/model/effort
profiles. Legacy LLM Wiki transport remains only for historical B0 evidence
and controlled comparative tests, not as production fallback.

The branch-local OpenWiki authoring proxy forwards exactly the native
`openwiki_begin`, `openwiki_submit_plan`, `openwiki_next_page`,
`openwiki_inspect_page_claims`, `openwiki_submit_page`, and
`openwiki_finish` lifecycle tools, plus the bounded mechanical
`atlas_read_source`, `atlas_read_sources` and `atlas_write_page`.
Single/path-batch/paged reads return exact selected UTF-8 text; an oversized
batch fails without silent truncation. Page writes bind to the active native
job. Both hosts use the same operational prompt and retain tool traces.
No arbitrary shell, file access, connectors, or acceptance tools are exposed
to the author. Native completion and Claim evidence are independently verified.

Codex uses ephemeral read-only execution with an explicit MCP tool allowlist.
Claude Code uses authenticated `claude -p`, explicit MCP configuration,
disabled built-in tools and the same allowlist. Configure each stage explicitly,
e.g. `{"provider":"claude","model":"sonnet","effort":"high","guidance":""}`.
Do not mix provider-specific model names. The installed CLI, provider adapter,
prompt and effective profile identities are recorded. Native structured
messages preserve system/user roles; failures preserve attempt evidence.
The producer's Node, dist and production closure identity is also bound.
See [OpenWiki integration](openwiki-integration.md) and
[verification](verification.md); development component qualification is not
a claim of production image or cross-platform acceptance.

## Consistent entity naming during updates

The retained native parser rejects incomplete update extraction, including
duplicate entity rows differing only by capitalization. Keep that check. The
Codex qualification profile appends the following to the retained `open.guidance`
through the existing stage configuration; all other stage settings remain
unchanged. The original PoC9 defaults are preserved.

```text
List each entity once, including when a heading or table capitalizes the same name differently. Use one consistent spelling for that entity in e and statement participants. Preserve verbatim quotes. Do not merge distinct referents or discard statements, conditions, uncertainty or source evidence to achieve uniqueness.
```

Changing guidance changes the extraction reuse identity. The retained failed
response remains evidence; this configuration is not an automatic retry or a
post-processing merge of model output.

## Extraction quality fixture

Atlas retains the full Markdown of each Wiki page in Git. For native OpenWiki, the versioned extraction passage first removes only verified machine generation/verification timestamps; the authoritative page remains unchanged. The extraction passage omits link-only directory tables and standalone links in named navigation sections such as Map, Related, and See also. Factual tables, prose with links, and fenced examples stay in the passage. Statement payloads from new extractions carry a `modality` list for native mood qualifiers. The native resolver keeps these statements outside factual relation bindings.

Run `python -m pytest -q tests/test_extraction_quality.py` for the controlled PETG fixture. It checks four navigation fragments, five evidence fragments, both native mood representations and reuse after a navigation-only edit. This measures passage selection and representation. General model extraction quality requires separately labeled sources and live evaluations.

The extraction trace includes `cache_reason` for each page. Reuse requires matching filtered input, model/adapter profile, native parser and codec contract, and a complete retained response. The earlier PETG audit recorded five model pages and zero reused pages on its second ingestion. The historical trace leaves the reason for those misses unknown.
