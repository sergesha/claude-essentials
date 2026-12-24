# Changelog

All notable changes to this project are documented here.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.3.1](https://github.com/sergesha/claude-essentials/compare/continuous-learning-v0.3.0...continuous-learning-v0.3.1) (2026-12-24)


### Bug Fixes

* **code-intel:** handle removed hook installations with reload guidance ([6dcbb2a](https://github.com/sergesha/claude-essentials/commit/6dcbb2a06cedfa06865e9de03b593eb96360cfca))
* **code-intel:** handle removed hook installations with reload guidance ([ea1a62d](https://github.com/sergesha/claude-essentials/commit/ea1a62dc3516106268b61e26112ba96bf488d349))
* **continuous-learning:** keep previews read-only and verify findings before cleanup ([#205](https://github.com/sergesha/claude-essentials/issues/205)) ([551bbd8](https://github.com/sergesha/claude-essentials/commit/551bbd81f9163af51ab4676953e1aa575afb6558))

## [0.3.0](https://github.com/sergesha/claude-essentials/compare/continuous-learning-v0.2.0...continuous-learning-v0.3.0) (2026-09-11)


### Features

* add continuous-learning plugin ([7dde0f4](https://github.com/sergesha/claude-essentials/commit/7dde0f4cc2d3c8b3d42f2682f083af3549c737f2))
* **continuous-learning:** add native Codex integration ([#67](https://github.com/sergesha/claude-essentials/issues/67)) ([86cd948](https://github.com/sergesha/claude-essentials/commit/86cd94845150e6c5ec1cac750d945aa7ee7b3986))

## [0.2.0](https://github.com/sergesha/claude-essentials/compare/continuous-learning-v0.1.0...continuous-learning-v0.2.0) (2026-09-06)


### Features

* **continuous-learning:** add native Codex integration ([#67](https://github.com/sergesha/claude-essentials/issues/67)) ([192c3c8](https://github.com/sergesha/claude-essentials/commit/192c3c8296b0653f71435712025767b51e8cea81))

## [0.1.0] - 2026-07-02

### Added
- Initial release: capture runtime surprises tagged `continuous-learning` in a terse
  `[slug] surprise -> what to change` format, then promote accumulated findings into a
  project's own versioned skills/docs/commands via `/learn`.
