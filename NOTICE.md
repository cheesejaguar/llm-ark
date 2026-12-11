# Notices

LLM Ark is licensed under the MIT License (see `LICENSE`). That license covers this
application only. **Every archived model keeps its own license**, as declared by its
publisher; LLM Ark records the declared license but does not grant any rights to models.

## Included third-party software

- **model-mirror** (`vendor/model-mirror/`), MIT License, Copyright (c) 2026 xlr8harder.
  https://github.com/xlr8harder/model-mirror — the download and verification engine.
- **huggingface_hub** and **hf_xet**, Apache License 2.0, Hugging Face.
- **FastAPI**, **Starlette**, **Pydantic**, **Uvicorn**, **httpx**: MIT / BSD licenses.
- **argon2-cffi**: MIT License.
- **React**, **React Router**, **react-markdown**: MIT License.
- **Archivo** (variable) font, SIL Open Font License 1.1, Omnibus-Type; served locally via
  Fontsource.
- **JetBrains Mono** (variable) font, SIL Open Font License 1.1, JetBrains; served locally
  via Fontsource.

Full dependency lists with versions are in `backend/uv.lock` and
`frontend/package-lock.json`; release images include an SPDX SBOM.

LLM Ark is an independent project. It is not affiliated with, endorsed by, or sponsored by
Hugging Face or the model-mirror author.
