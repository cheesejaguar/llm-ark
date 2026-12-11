# Impeccable audit (technical) — 2026-12-11, after the critique fixes

Scope: the built SPA (`frontend/`) served by the backend, routes Library, inspector (all tabs),
Add model, Transfers, Settings, first-run setup, storage states. Evidence: Playwright + axe runs,
Assessment B browser measurements, detector, source review.

## Audit health score

| Dimension | Score | Evidence |
|---|---|---|
| Accessibility | 3 | axe WCAG 2.0/2.1/2.2 A+AA clean on 7 routes in both themes; skip link, focus moved to inspector heading and restored on close; native dialogs; status = shape + words; strip has a text equivalent; phone overlay makes the background `inert`. Not 4: screen-reader output not verified with VoiceOver/NVDA; hover-only `title` on strip cells (the counts and Files tab carry the same information). |
| Performance | 3 | Main bundle 342 kB (105 kB gzip), markdown renderer lazy-loaded (118 kB on demand); fonts self-hosted woff2 subsets; 1,013-model table renders in ~0.2 s, filters in ~33 ms, no long tasks observed; rows use `content-visibility: auto`. Not 4: no route-level code splitting beyond markdown; list is not virtualized (not needed at 1,000). |
| Theming | 4 | All colors from tokens; light and graphite-dark both defined, plus `prefers-color-scheme` and a manual override; focus, selection and placeholders themed; `forced-colors` rule for the strip. Hard-coded values limited to the dialog backdrop and white text on the danger button. |
| Responsive | 4 | No horizontal page scroll at 320, 390, 640 (200% of 1280), 768, 1440; table becomes a list on phones; tablet rail keeps labels; 44 px targets on phone, ≥24 px everywhere (inline links exempt). Touch gestures: none custom (no drag surfaces), so nothing to break under touch; not tested on a physical device. |
| Implementation integrity | 3 | One button family, one input family, one notice component, one radius scale; DESIGN.md tokens match `tokens.css`. Minor: some inline `style` props for one-off spacing in Transfers and Settings. |
| **Total** | **17 / 20** | |

## Findings by severity

- **Fixed during this pass:** inspector overlay focus leak (2.4.11), placeholder contrast,
  nav accessible names not containing visible text (2.5.3), `dl` grouping, `aria-label` on a
  role-less log, offline integrity claim, missing verification age on narrow screens.
- **Low, open:** inline `style` props in Transfers/Settings for spacing; tabs scroll at 320 px without
  an overflow hint; demo-mode buttons not visually disabled.

## Positive findings

- Status is never conveyed by color alone anywhere in the app.
- Reduced motion removes every transition; nothing depends on animation.
- Strict CSP (`script-src 'self'`, no inline styles from markup) holds; React style props use the CSSOM.
