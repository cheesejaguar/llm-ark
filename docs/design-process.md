# Design process record

What actually ran, in order, with versions. Nothing here is aspirational.

## Skills

| Skill | Source / version | How it was used |
|---|---|---|
| Impeccable | Installed globally, v4.10.0 (`~/.claude/skills/impeccable`). A newer v4.13.8 exists; not updated mid-session. | init → PRODUCT.md, `concept-seed`, surface brief, design hook on every UI file write, critique (dual sub-agent), audit, polish |
| Taste Skill (`design-taste-frontend`) | `Leonxlnx/taste-skill@952435f` (tasteskill 2.5.1), reviewed, then a trimmed copy vendored to `.claude/skills/design-taste-frontend/` with its Stop hook removed (see `VENDORED.md`) | Art-direction lens for the two concepts; `copy-lint.mjs` on rendered pages; its app-relevant browser checks reproduced in Playwright |

Taste Skill 2.5.1 targets marketing websites (heroes, photographs, one section per screen).
LLM Ark is an Operate-mode app, so those rules were not applied; its checks for one system,
focus and keyboard, tap size, 320 px overflow, reduced motion, contrast, verb-plus-object
buttons and no violet were.

## Commands and checks that ran

1. `impeccable context` → `NO_PRODUCT_MD`; init run with a simulated interview because the brief
   said to proceed without waiting. Inferences are labeled in PRODUCT.md.
2. `impeccable concept-seed --scope direction --mode operate` → seed reference
   `seed:39f613d42ec88e95`, assigned grounded candidate 6 (safe-deposit compartments).
3. Two HTML concepts (`design/concepts/`), captured at 1440 and 390 in both themes with
   Playwright; choice and raises recorded in `design/DECISION.md`.
4. `impeccable surface-brief write frontend/src/pages/Library.tsx …` (direction contract in
   `.impeccable/surfaces/`).
5. Design hook (`impeccable@1`) on every front-end write. One finding during mockups
   (low contrast: `--muted` 4.4:1 and `--warn` 4.2:1 on paper); fixed by darkening both tokens.
6. Playwright suite (`frontend/e2e/`): axe-core 4.14 with WCAG 2.0/2.1/2.2 A and AA tags on seven
   routes in both themes. It found and drove fixes for: nav link names not containing their
   visible text (2.5.3), a `dl` with a non-`dt`/`dd` child, and `aria-label` on a role-less `div`.
7. Taste `copy-lint.mjs --kind software` on eight rendered pages: **0 FAIL**. Waived WARN
   `copy-stat-strip`: it reads the table's Revisions column and the integrity counts
   ("12 verified · 2 missing · 0 damaged", required by the brief) as a stat strip.
8. Impeccable critique: Assessment A (design review with `critique-rubric.md`) and Assessment B
   (detector + browser measurements) as two isolated sub-agents. Results and the fixes they
   drove are below.

## Manual checks (WCAG 2.2 AA)

Recorded from the screenshots and keyboard runs in this session:

- Keyboard: skip link is the first stop and visible; every control reachable; opening a model
  moves focus to its heading; Escape or Close returns focus to the row link; dialogs are native
  `<dialog>` with focus returned to the opener.
- Focus visible: 2 px copper outline with offset on every interactive element; not obscured by the
  sticky table header (the header sits above the scroll area, rows scroll beneath it).
- Status never by color alone: every status has a distinct glyph shape and words; the integrity
  strip has a text equivalent and visible counts.
- Reflow: no horizontal page scroll at 320 px and at 640 px (200% of 1280); the data table becomes
  a list on narrow screens instead of scrolling sideways.
- Targets: all controls ≥ 24 px; 44 px on phone layouts.
- Reduced motion: transitions removed; nothing depends on animation.
- Not verified manually: screen-reader output with VoiceOver/NVDA, Windows High Contrast beyond
  a `forced-colors` rule, real touch devices.

## Critique results and fixes

See `docs/design-review/critique.md`. Before and after screenshots:
`docs/design-review/before/` and `docs/screenshots/` (after).
