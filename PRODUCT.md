# Product

<!-- impeccable:product-schema 1 -->

> Interview note: written through Impeccable `init` with a simulated interview.
> The owner's brief said to make reasonable choices without waiting, so every
> answer below comes from that brief. Lines marked *(inferred)* are my reading,
> not a confirmed answer; correct them here rather than in code.

## Platform

web

## Stack

Delegated with a default in the brief: Python/FastAPI, a supervised durable
worker, SQLite on appdata; React + TypeScript + Vite built into one multi-stage
Docker image. No external database, no Redis, no runtime front-end build.

## Users

The primary user is one person who owns an Unraid server and keeps a
long-lived collection of open-weight models on it. They come back to it now
and then, not daily: to add a model they just read about, to see whether an
earlier download finished, and occasionally to check that what they saved is
still intact. They know what a Hugging Face repo ID is, what a commit is, and
roughly how big a 70B quantization is. They are not shopping for a SaaS.
*(inferred)* They usually open the app from a laptop on the home LAN or over
Tailscale; sometimes from a phone to check a long transfer.

Secondary: whoever restores the archive on another machine after a failure,
possibly the same person years later, possibly with no internet.

## Product Purpose

LLM Ark keeps an exact, usable copy of Hugging Face model repositories on local
storage so the owner still has the weights after a publisher changes or removes
a model, or the internet is unavailable. Success means: every saved revision is
pinned to an immutable commit, verifiable offline by rehashing its bytes, and
usable directly from disk without the app.

## Positioning

A seed vault for models, built on model-mirror's integrity engine, packaged for
Unraid. What a neighbor cannot truthfully copy: multiple immutable revisions per
repo side by side, each a complete verified snapshot published atomically; the
archive rebuilds its catalog from disk alone; verification rehashes payload
bytes rather than trusting a cached flag.

## Operating Context

- Runs as a Docker container on Unraid with `/config` on appdata (cache pool)
  and `/archive` on a dedicated array share. Disks are often spinning HDDs.
- Large transfers (tens to hundreds of GB) run for hours; the browser may close
  and reconnect.
- Hugging Face may be unreachable, a repo may be gated, renamed or deleted.
- Restore happens by copying the archive directory to another host.

## Capabilities and Constraints

- Public repos work without a Hugging Face login; a read-only fine-grained
  token is optional for private or gated repos. The token is never shown or
  returned after saving.
- Complete repos by default (config, tokenizer, model card, license and every
  weight file). Local file imports explicitly identify the smaller set of files collected.
- Optional maintenance windows verify saved files. Checking followed labs and delivering
  notifications to external services require separate opt-in.
- Explicit actions only: check for a new revision is read-only; archiving a new
  revision is a separate confirmed action; removal quarantines with undo; purge
  is separate and explicit.
- The Library is organised the way people think about models: lab → family →
  version → release → builds, so every quantization (GGUF, AWQ, MLX…) of one
  release sits together. Grouping comes from the publisher's declared base
  model when there is one, and can be corrected by hand.
- Discover (added at the owner's request, 2026-12-11) surfaces what is new and
  popular on Hugging Face, like Overseerr does for films: labs act as channels
  you can follow, and "For you" ranks picks with plain reasons. It reads public
  listings anonymously when opened, caches them, and can be switched off.
- No cloud account, telemetry, model registry service, inference server, or
  automatic publishing or seeding in v1.
- A checksum pass proves file integrity, not model quality or runtime
  compatibility; the UI must not imply otherwise.

## Brand Commitments

- Name: LLM Ark. Brand line: "Keep the weights when the cloud goes dark."
- The metaphor lives in the brand (name, icon, line), never in labels: actions
  read "Add model", "Verify offline", "Retry download".
- One custom ark icon. Warm mineral paper and ink, a muted copper accent,
  structural hairlines (owner-pinned aesthetic).
- Built on a fork of xlr8harder/model-mirror (MIT); attribution is visible and
  the app does not imply affiliation with Hugging Face or the upstream author.

## Evidence on Hand

- No real archive data, screenshots, testimonials, or users yet. Do not invent
  any. Demo data exists only in an explicit demo mode and is labeled as such.
- Smoke fixture: `trl-internal-testing/tiny-Qwen2ForCausalLM-2.5` (public,
  ~21 MB).

## Product Principles

1. The bytes on disk are the truth; the database is an index that can be
   rebuilt from them.
2. Never imply integrity: every "intact" claim names when it was checked and
   how (full rehash vs. size-only), with counts.
3. Nothing changes a saved copy silently. New revisions are new snapshots;
   removals are reversible until an explicit purge.
4. Trouble gets precise, humane language that says what happened, what was
   not touched, and what to do next.
5. Quiet by default: the archive is something you tend, not a dashboard you
   watch.

## Accessibility & Inclusion

WCAG 2.2 AA. Status is never conveyed by color or animation alone. Full
keyboard operation, visible focus, 200% zoom and 320 px reflow, reduced motion
respected.
