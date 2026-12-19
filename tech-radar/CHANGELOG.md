# Changelog

## [0.7.3](https://github.com/sergesha/claude-essentials/compare/tech-radar-v0.7.2...tech-radar-v0.7.3) (2026-12-19)


### Bug Fixes

* **knowledge-atlas:** retain disputed revisions across retries and update runtime dependencies ([#193](https://github.com/sergesha/claude-essentials/issues/193)) ([3f74afe](https://github.com/sergesha/claude-essentials/commit/3f74afe541ec083d1f866451883e1ab4b08bb429))

## [0.7.2](https://github.com/sergesha/claude-essentials/compare/tech-radar-v0.7.1...tech-radar-v0.7.2) (2026-12-17)


### Bug Fixes

* correct SpeciFlow storage and Tech Radar collection ([88235b6](https://github.com/sergesha/claude-essentials/commit/88235b66656b7d3ad02bcf8e507410cc894d89f0))
* **tech-radar:** isolate scoring batches and retain corrected reports ([516264e](https://github.com/sergesha/claude-essentials/commit/516264e673ef7797d91e6c7c688bbb2460016a72))

## [0.7.1](https://github.com/sergesha/claude-essentials/compare/tech-radar-v0.7.0...tech-radar-v0.7.1) (2026-09-13)


### Bug Fixes

* **code-intel:** handle removed hook installations with reload guidance ([6dcbb2a](https://github.com/sergesha/claude-essentials/commit/6dcbb2a06cedfa06865e9de03b593eb96360cfca))
* **code-intel:** handle removed hook installations with reload guidance ([ea1a62d](https://github.com/sergesha/claude-essentials/commit/ea1a62dc3516106268b61e26112ba96bf488d349))

## [0.7.0](https://github.com/sergesha/claude-essentials/compare/tech-radar-v0.6.2...tech-radar-v0.7.0) (2026-09-11)


### Features

* **tech-radar:** add native Codex integration ([#71](https://github.com/sergesha/claude-essentials/issues/71)) ([dc65b8f](https://github.com/sergesha/claude-essentials/commit/dc65b8faef214484c3d018aa67ef707d5fe7034b))
* **tech-radar:** restore plugin in shared marketplace ([#65](https://github.com/sergesha/claude-essentials/issues/65)) ([f907dab](https://github.com/sergesha/claude-essentials/commit/f907dab10b5aba035ff8d915574bb47f091bffdd))


### Bug Fixes

* align Claude Code and Codex plugin declarations for full symmetry ([378a46f](https://github.com/sergesha/claude-essentials/commit/378a46fa14610886703c994d10b311bcdea93e9c))
* **tech-radar:** reload changed SearXNG config ([#76](https://github.com/sergesha/claude-essentials/issues/76)) ([c4981e9](https://github.com/sergesha/claude-essentials/commit/c4981e93e301d45537217d81b417032638f29919))

## [0.6.2](https://github.com/sergesha/claude-essentials/compare/tech-radar-v0.6.1...tech-radar-v0.6.2) (2026-09-11)


### Bug Fixes

* align Claude Code and Codex plugin declarations for full symmetry ([4cfb43a](https://github.com/sergesha/claude-essentials/commit/4cfb43aa2d03cf058e2eb5df4e14784a52723a24))

## [0.6.1](https://github.com/sergesha/claude-essentials/compare/tech-radar-v0.6.0...tech-radar-v0.6.1) (2026-09-07)


### Bug Fixes

* **tech-radar:** reload changed SearXNG config ([#76](https://github.com/sergesha/claude-essentials/issues/76)) ([dffc1f7](https://github.com/sergesha/claude-essentials/commit/dffc1f75f4e46194b7cc48fff5fe93c3a2f52d74))

## [0.6.0](https://github.com/sergesha/claude-essentials/compare/tech-radar-v0.5.0...tech-radar-v0.6.0) (2026-09-06)


### Features

* **tech-radar:** add native Codex integration ([#71](https://github.com/sergesha/claude-essentials/issues/71)) ([c82073b](https://github.com/sergesha/claude-essentials/commit/c82073b42d4ef328a3e5ed23ad7b3e90eebe29a7))
* **tech-radar:** restore plugin in shared marketplace ([#65](https://github.com/sergesha/claude-essentials/issues/65)) ([1aac794](https://github.com/sergesha/claude-essentials/commit/1aac7945466696a101815729508782048df53d63))

## [0.5.0](https://github.com/sergesha/claude-tech-radar/compare/v0.4.0...v0.5.0) (2026-07-23)


### Features

* **plugin:** depend on maintained redis-memory (claude-essentials), drop bundled bridge ([e0aa108](https://github.com/sergesha/claude-tech-radar/commit/e0aa10824c7306086b0f104963e0a542c8527db7))
* **plugin:** depend on the maintained redis-memory plugin, drop the bundled bridge ([98868b3](https://github.com/sergesha/claude-tech-radar/commit/98868b377f9b06f8ac838a16ee0cdb3b4cb2405f))

## [0.4.0](https://github.com/sergesha/claude-tech-radar/compare/v0.3.0...v0.4.0) (2026-07-23)


### Features

* **collect-news:** cross-run seen-URL dedup as step 5 — corpus-wide kv index, corpus_duplicates_skipped stat ([dd366de](https://github.com/sergesha/claude-tech-radar/commit/dd366de0cb682db3f028c042c9cbd8253679fd38))
* **collect-news:** cross-run seen-URL dedup as step 5 (corpus_duplicates_skipped) ([23e9e07](https://github.com/sergesha/claude-tech-radar/commit/23e9e07edbf248bd1858a1d0209aaf2c63ff13c9))

## [0.3.0](https://github.com/sergesha/claude-tech-radar/compare/v0.2.0...v0.3.0) (2026-07-10)


### Features

* supervise the search stack with Quadlet units (compose stays as fallback) ([#6](https://github.com/sergesha/claude-tech-radar/pull/6)) ([b569768](https://github.com/sergesha/claude-tech-radar/commit/b56976800e402f298f717bdaccaf3188d0478ae0))

## [0.2.0](https://github.com/sergesha/claude-tech-radar/compare/v0.1.1...v0.2.0) (2026-07-09)

Hand-released: the version was bumped in-PR, bypassing release-please.
Recorded here retroactively; the manifest was reconciled to 0.2.0 and the
v0.2.0 tag added after the fact.

### Bug Fixes

* mount searxng config read-only from CLAUDE_PLUGIN_DATA ([#4](https://github.com/sergesha/claude-tech-radar/pull/4)) ([c2cdec5](https://github.com/sergesha/claude-tech-radar/commit/c2cdec5))

## [0.1.1](https://github.com/sergesha/claude-tech-radar/compare/v0.1.0...v0.1.1) (2026-07-02)


### Bug Fixes

* **hook:** start the Docker stack non-blocking so first run isn't killed by timeout ([f920929](https://github.com/sergesha/claude-tech-radar/commit/f920929bf3409ec1f7e39b98253edf19acf97e22))
* redis-memory-mcp does not inherit shell env vars ([#2](https://github.com/sergesha/claude-tech-radar/issues/2)) ([20c1e5f](https://github.com/sergesha/claude-tech-radar/commit/20c1e5f8af640333645b39c9c1f8c31084e8bcde))
