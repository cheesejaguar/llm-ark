# Vendored Taste Skill (review copy)

- Source: https://github.com/Leonxlnx/taste-skill, path `skills/taste-skill/`
- Pinned commit: `952435f63acece7d2fcb4b4d3c1786c1c43603e0` (tasteskill 2.5.1), MIT, (c) 2026 Leonxlnx
- Installed name: `design-taste-frontend` (project scope only; global agent config untouched)

What was copied and why:
- `SKILL.md` with its frontmatter `hooks:` block removed. The upstream Stop hook
  runs `scripts/gate.mjs` on every stop; it was not reviewed for this project and
  targets marketing pages, so it is not installed.
- `references/` subset used as a review lens for an app UI: system, motion,
  copy, copy-tells, copy-voice, gate, perf, icons, layout-v4.
- `scripts/copy-lint.mjs` only. Reviewed: reads files, no child processes, no
  network. The Chrome-driving checkers (`gate.mjs`, `consistency.mjs`,
  `shoot.mjs`, `perf.mjs`) spawn browsers and `consistency.mjs` fetches external
  links; they were not reviewed in full and are not vendored. Their
  app-relevant checks are reproduced in the Playwright suite (see
  `docs/design-process.md`).
- Not copied: `install.sh`, `assets/` (photographs, marketing kit), sponsor images.

This skill builds marketing websites. LLM Ark is an Operate-mode app, so only
its app-relevant checks apply: one system, focus and keyboard, tap size,
320px overflow, reduced motion, contrast, copy rules (verb + object buttons,
no stock phrases), no violet.
