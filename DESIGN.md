# Design

Direction: **Register**, an archive instrument. Chosen from two concepts
(see `design/DECISION.md`). This file states the system the app implements;
`frontend/src/styles/tokens.css` is the source of truth for values.

## World in one paragraph

Warm mineral paper and ink, one muted copper accent, structural hairlines.
The screen is a working register of what is saved: a dense, quiet table that
you scan, and a side inspector that answers "is this copy whole?" with
counts, a date, a method, and the integrity strip. Brand lives in the ark
mark, the copper, and the precision of the type. Labels never borrow the ark
metaphor.

## Color

Strategy: Restrained. Mineral neutrals tinted warm-grey (not cream), copper
reserved for the primary action, current selection and the focus ring, and
three state colors that only appear where they carry meaning.

| Token | Light | Dark | Use |
|---|---|---|---|
| `--paper` | `#ebe8e1` | `#171816` | app ground, rail |
| `--sheet` | `#f6f4ef` | `#1f201d` | inspector, inputs, dialogs |
| `--ink` | `#1d1e1b` | `#ebe7de` | text, verified strip cells |
| `--ink-2` | `#474842` | `#c7c3b8` | secondary text, icons |
| `--muted` | `#625f57` | `#a19e93` | meta text (≥4.5:1 on paper and sheet) |
| `--rule` | ink @ 13% | ink @ 11% | hairlines |
| `--rule-strong` | ink @ 28% | ink @ 24% | control borders |
| `--copper` | `#9a5530` | `#d08f62` | primary button, selection, focus |
| `--copper-ink` | `#7d3f1f` | `#e0a77e` | copper text and links |
| `--ok` | `#2f6a55` | `#82bba4` | verdigris; success notes only |
| `--warn` | `#7a5605` | `#dcae4c` | needs attention |
| `--bad` | `#a3372a` | `#e57a69` | missing, damaged, failed |

Light and dark follow `prefers-color-scheme` with a manual override in
Settings. Dark is graphite ink, not black, with copper lifted for contrast.
Copper is reserved for the primary action, selection, focus, links and
progress fills; quiet controls use ink.

## Type

- UI: **Archivo** (variable, OFL, self-hosted via Fontsource). Width axis at
  92–94% for names and headings so long repo IDs fit; 100% for body.
  Weights 400 / 500 / 600 / 650.
- Hashes and paths only: **JetBrains Mono** (variable, OFL). Never as a
  "technical" costume for labels.
- Scale (rem, fixed): 0.75 · 0.8125 · 0.875 (base 14px) · 1 · 1.1875 · 1.375.
- `font-variant-numeric: tabular-nums` on sizes, rates, counts, dates.

## Layout

- Desktop (≥1100px): 216px nav rail · table · 440px inspector. The inspector
  is a route (`/library/:owner/:repo`) that keeps the table's query string
  and scroll position.
- Tablet (760–1099px): an 84px rail with small labels under the icons and the
  active-transfer count; the inspector overlays the table as a sheet and
  everything behind it becomes `inert`.
- Phone (<760px): bottom tab bar (Library, Transfers, Settings); the table
  becomes a list with the same primary action and the verification age under
  each status; the inspector is a full-screen page with a Back control.
- Whenever the "Last verified" column is hidden, the age moves into the status
  cell ("checked 12 days ago"); after 90 days it reads "last checked …" in the
  warning color.
- 8px spacing grid; dense rows 44px minimum target height.

## Components

- **Buttons:** primary (copper fill), secondary (sheet + strong rule),
  quiet (ink text, no border: close, copy, back), danger (bad-colored text;
  filled only as the confirm button inside a destructive dialog).
  Radius 6px. Visible focus ring: 2px copper + 2px offset.
- **Inputs / selects:** native elements, 36px tall, strong rule border.
- **Table:** semantic `<table>` with sortable `<th>` buttons
  (`aria-sort`), hairline row rules, selected row tinted copper-wash with
  `aria-selected`. No zebra striping.
- **Status:** shape + text, never color alone. Filled square = intact;
  half-filled = in progress; dashed outline = missing; hatched = damaged;
  outline = not verified; cross = failed; struck square = gone upstream
  (local copy unaffected); dashed + "Unreachable · share offline" when the
  archive cannot be read, so the Library never claims integrity it cannot check.
- **Alerts:** full 1px border + tint (no side bars). The first sentence is
  the finding in bold; the rest says what was not touched and what to do.
- **Dialogs:** native `<dialog>` for destructive confirmations only;
  focus returns to the invoking control.

## Grouped Library

The default arrangement ("By lab") is one semantic table with collapsible
group rows: lab (tinted band), family + version, then the release. A release
with one build is a single row (release name, with "Original · BF16 ·
owner/repo" beneath); a release with several builds gets a header row ("70B
Instruct · 2 builds of meta-llama/Llama-3.3-70B-Instruct") and one indented row
per build, labelled by format and quantization levels. "List" keeps the flat
sortable table. Disclosure buttons carry `aria-expanded`; each build link's
accessible name ends with its repo ID.

## Discover

Labs as channels: a channel column (For you, Trending, Most downloaded, New
builds of your models, followed labs, All labs) beside a ranked feed in the
same register language as the Library: rank number, model name and lab, one
line of facts (parameters, ≈ size at BF16, modality, downloads, likes, age,
license, gated), and for picks a copper line of reasons. Actions are
secondary buttons ("Add…", which opens the Add model preview pre-filled) and a
quiet "Not interested". No posters, avatars or remote images. Below 1100px the
channel column becomes a select.

## Signature: the integrity strip

A slim (22px) strip in the inspector, one cell per file, cell width
proportional to bytes (tiny files get a floor so they stay visible, 4px
minimum), in path order. Verified = ink fill; missing = dashed bad outline,
empty; damaged = bad hatching; not checked = outline only. Under it: a byte
scale (0 and total only, since the floor makes a midpoint inexact), then counts as text
("12 verified · 2 missing · 0 damaged") and a link that jumps to the Files
tab filtered to the problem files. A caption states when and how it was
checked ("Full rehash today at 09:14"). The strip has `role="img"` with the
counts as its accessible name. It never animates, and a strip never appears
without its counts.

## Motion

150–200ms ease-out on hover and disclosure; nothing on page load; progress
bars move only when bytes move. `prefers-reduced-motion` disables all
transitions.

## Voice

Plain verbs on controls: "Add model", "Verify offline", "Retry download",
"Repair 2 files", "Move to quarantine". Trouble names what happened, what was
not touched, and the next step: "Archive share missing. No files written.",
"Archive intact. Hugging Face unreachable.", "Verification found 2 missing
files."

## Icon

One custom ark mark (`frontend/public/ark.svg`): a copper hull under an ink
cabin outline. Used for the favicon, the rail, and the Unraid template.
