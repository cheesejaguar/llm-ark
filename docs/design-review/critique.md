Method: dual-agent (A: design review sub-agent · B: detector + browser sub-agent), isolated, run 2026-12-11

# Impeccable critique — Library, Add model, inspector, failure states

Target: `frontend/src/pages/Library.tsx` (+ Inspector, AddModel, Transfers, StorageSetup).
Evidence: Playwright screenshots in `docs/design-review/before/`, live demo instance, source.

## Design health score (Assessment A, before fixes)

| # | Heuristic | Score |
|---|---|---|
| 1 | Visibility of system status | 2 |
| 2 | Match between system and real world | 3 |
| 3 | User control and freedom | 3 |
| 4 | Consistency and standards | 3 |
| 5 | Error prevention | 3 |
| 6 | Recognition rather than recall | 3 |
| 7 | Flexibility and efficiency | 2 |
| 8 | Aesthetic and minimalist design | 3 |
| 9 | Error recognition and recovery | 4 |
| 10 | Help and documentation | 3 |
| | **Total** | **29 / 40 (Good)** |

Specificity verdict: the inspector is product-specific (integrity strip with counts, method and
age; "Not verified on this server"; "gone from Hugging Face" glyph; finding-first copy that says
what was not touched). The Library shell is category-standard; its specificity lives in labels.
Owner pins honored: no gradients, KPI tiles, badges or glow.

## Assessment B (detector + browser)

- `impeccable detect --json frontend/src`: 0 findings (62 rules).
- `detect` on built `index.html`: 1 advisory, `repeating-stripes-gradient` on the damaged-file
  hatching. **False positive**: the hatching carries meaning and is paired with counts
  (recorded in `.impeccable/critique/ignore.md`).
- URL scan and overlay: the URL scan only reached the sign-in page; overlay injection was blocked by
  the app's own CSP (`script-src 'self'`), which is the intended behaviour.
- Browser measurements at 1440 and 390, light and dark, 5 routes: no horizontal overflow; no text
  below 4.5:1 except disabled buttons (exempt) and **light placeholders at 4.17:1**; every tab stop
  has a visible 2 px outline (4.6–8.7:1); no unnamed images or controls; no truncation; no console
  errors. **Finding: at 390 px the inspector overlay left the covered list in the tab order**, so
  focus could land on hidden controls (WCAG 2.4.11).

Agreement: both assessments independently flagged the narrow-screen layer (A: missing
verification age and unlabeled tablet rail; B: overlay focus). The detector caught nothing A missed;
A's top issue (offline integrity claim) is invisible to static tools.

## Priority issues and what was done

| Pri | Issue | Fix | Status |
|---|---|---|---|
| P1 | Library said "Intact · just now" while the archive share was unmounted | Rows read "Unreachable · share offline" (dashed glyph); inspector shows an offline finding; rail says "offline" and hides a meaningless "— free"; banner says saved models are untouched | Fixed |
| P1 | "Intact" shown without when or how below 1280 px and on phones | Verification age moves into the status cell when the date column is hidden; older than 90 days reads "last checked …" in warning tone | Fixed |
| P1 | No way to tend the collection in bulk (restore ends with "verify each model") | "Verify all" / "Verify these N" with size and HDD time estimate, backed by `POST /api/verify-many`; adopt dialog points to it | Fixed |
| P2 | Attention count disagreed with its filter and was inert | One definition (damaged, missing, failed, not verified here); the count is a button that applies the filter; up to three recent failures listed | Fixed |
| P2 | Tablet rail was icon-only with hidden labels | 84 px rail with labels under icons and the active count | Fixed |
| B | Phone inspector left background controls focusable | Everything behind the overlay is `inert` at ≤1099 px; E2E asserts 40 tabs never leave the overlay | Fixed |
| B | Light placeholders 4.17:1 | Placeholder uses solid `--muted` | Fixed |
| Minor | Two "Add model" buttons and filters on an empty library | Toolbar hidden until there is something to filter; one primary action plus a link to the 21 MB test model | Fixed |
| Minor | Esc in the search box closed the inspector | Escape ignored while typing | Fixed |
| Minor | Quarantining a model gone from Hugging Face had no last-copy warning; red button as loud as Inspect | Warning in the dialog; quiet danger button with an ellipsis | Fixed |
| Minor | Copper used on close/copy controls | Quiet buttons use ink; copper stays for primary, selection, focus, links, progress | Fixed |
| Minor | Strip midpoint label inaccurate (weight floor); scale in mono; verified cells `--ink-2` | Scale shows 0 and total only, UI font; verified cells use `--ink` | Fixed |
| Minor | Paths broke mid-segment | `<wbr>` after each `/` | Fixed |
| Minor | Transfer detail didn't say what Stop keeps | One line under the progress bar | Fixed |
| Minor | "Revisions 0", "Partial · 0 B", "not here yet", "Phase: downloading", "disk is full while" | "—", "Starting", "not verified here", plain-language phase log lines, "filled up while" | Fixed |
| Minor | Settings identity grid orphan cell; restore docs not reachable from the app | Cell removed; "Restoring on another machine" section in Settings | Fixed |
| Minor | Add model file list showed only 8 when >200 files | Full list, largest first | Fixed |
| Deferred | Keyboard shortcuts (`/` for search), multi-select, scheduled scrub | Recorded as follow-ups; not needed for v1 acceptance | Open |
| Deferred | Demo-mode action buttons look enabled, then explain they're disabled | Demo-only; message is clear | Open |
| Deferred | Inspector tabs clip "Model card" at 320 px (scrollable, thin scrollbar) | Acceptable; tabs scroll | Open |

## Rerun

After the fixes the full Playwright suite (flows, axe in both themes, keyboard, reflow, reduced
motion, 1,000 models, phone overlay focus) was rerun and screenshots regenerated in
`docs/screenshots/` (compare with `docs/design-review/before/`).
