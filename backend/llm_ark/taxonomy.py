"""Model taxonomy: lab → family → version → release → quantizations.

Hugging Face does not publish a family/version hierarchy, so it is derived, in this order:
  1. a manual override set by the owner (always wins);
  2. the repo's declared base model (card `base_model` / tags `base_model:quantized:<id>`),
     which folds quantized and converted uploads (bartowski, unsloth, …) onto the original;
  3. the repo name itself.
Family and version are parsed from the base model's name with conservative rules. Everything
here is pure and offline: inputs come from Hub metadata at lookup time or from the archived
README front matter and config.json on disk.
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path

import yaml

from .hub import weight_groups
from .layout import LayoutError, open_regular, safe_child, validate_repo_id

# Publishers ("channels"): Hub owner → display name. Unknown owners display as-is.
LABS: dict[str, str] = {
    "meta-llama": "Meta",
    "facebook": "Meta",
    "Qwen": "Qwen (Alibaba)",
    "mistralai": "Mistral AI",
    "google": "Google",
    "deepseek-ai": "DeepSeek",
    "microsoft": "Microsoft",
    "openai": "OpenAI",
    "nvidia": "NVIDIA",
    "allenai": "Ai2",
    "ibm-granite": "IBM Granite",
    "HuggingFaceTB": "Hugging Face",
    "moonshotai": "Moonshot AI",
    "zai-org": "Z.ai",
    "THUDM": "Z.ai",
    "MiniMaxAI": "MiniMax",
    "tencent": "Tencent",
    "baidu": "Baidu",
    "CohereLabs": "Cohere",
    "CohereForAI": "Cohere",
    "apple": "Apple",
    "ai21labs": "AI21",
    "tiiuae": "TII",
    "stepfun-ai": "StepFun",
    "internlm": "InternLM",
    "01-ai": "01.AI",
    "LiquidAI": "Liquid AI",
    "arcee-ai": "Arcee",
    "NousResearch": "Nous Research",
    "nomic-ai": "Nomic",
    "BAAI": "BAAI",
    "xai-org": "xAI",
    "ByteDance-Seed": "ByteDance Seed",
    "inclusionAI": "inclusionAI",
}
# Fictional publishers used only by demo mode.
DEMO_LABS = {"northwind": "Northwind Labs", "tidal-labs": "Tidal Labs", "kestrel": "Kestrel AI", "basalt": "Basalt",
             "copperhead": "Copperhead"}

# Known quantizer/converter accounts: never treated as the lab when a base model is declared.
QUANTIZERS = {"bartowski", "unsloth", "TheBloke", "lmstudio-community", "mlx-community", "QuantFactory", "mradermacher",
              "MaziyarPanahi", "RedHatAI", "neuralmagic", "turboderp", "ggml-org", "second-state", "NexaAI"}

FAMILY_CASE = {
    "llama": "Llama", "gemma": "Gemma", "qwen": "Qwen", "mistral": "Mistral", "mixtral": "Mixtral", "phi": "Phi",
    "granite": "Granite", "olmo": "OLMo", "smollm": "SmolLM", "deepseek": "DeepSeek", "gpt": "GPT", "oss": "OSS",
    "falcon": "Falcon", "yi": "Yi", "kimi": "Kimi", "glm": "GLM", "minimax": "MiniMax", "hermes": "Hermes",
    "command": "Command", "nemotron": "Nemotron", "magistral": "Magistral", "devstral": "Devstral", "codestral": "Codestral",
    "ministral": "Ministral", "pixtral": "Pixtral", "embed": "Embed", "text": "Text", "small": "Small", "large": "Large",
    "medium": "Medium", "nomic": "Nomic", "jamba": "Jamba", "internlm": "InternLM", "lfm": "LFM", "seed": "Seed",
}

QUANT_TAGS = {
    "gguf": "GGUF", "awq": "AWQ", "gptq": "GPTQ", "exl2": "EXL2", "exl3": "EXL3", "mlx": "MLX", "fp8": "FP8",
    "bitsandbytes": "bitsandbytes", "4-bit": "4-bit", "8-bit": "8-bit", "compressed-tensors": "compressed",
    "onnx": "ONNX", "openvino": "OpenVINO",
}
QUANT_SUFFIX = re.compile(
    r"(?i)[-_.](gguf|awq|gptq|exl2|exl3|mlx|fp8|int4|int8|4bit|8bit|bnb|onnx|openvino|i1|imatrix|q\d(_[a-z0-9]+)*|"
    r"\d+(\.\d+)?bpw|w4a16|w8a8|nf4|dynamic|unsloth)(?=$|[-_.])"
)
SIZE = re.compile(r"(?i)^(\d+x)?\d+(\.\d+)?[bmk]$|^a\d+(\.\d+)?b$|^e\d+b$")
DATE = re.compile(r"^(\d{4}|\d{6}|\d{8})$")
VERSION = re.compile(r"^(v?\d+(\.\d+)*[a-z]?|[A-Za-z]\d+(\.\d+)*)$")
GLUED = re.compile(r"^([A-Za-z]+?)(\d+(?:\.\d+)*)$")  # Qwen3, SmolLM3, Qwen2.5


@dataclass
class Taxon:
    lab: str
    lab_name: str
    family: str
    version: str
    release_id: str  # the base model repo id the quantizations share
    release_label: str  # human label for the release within its version, e.g. "70B Instruct"
    quant_kind: str  # "original", "GGUF", "AWQ", …
    quant_levels: list[str] = field(default_factory=list)  # e.g. ["Q4_K_M", "Q8_0"] or ["BF16"]
    base_relation: str | None = None  # quantized | finetune | adapter | merge | None
    source: str = "name"  # manual | hub | card | name
    base_model: str | None = None

    def to_json(self) -> dict:
        return asdict(self)


def lab_name(owner: str) -> str:
    return LABS.get(owner) or DEMO_LABS.get(owner, owner)


def _case(token: str) -> str:
    if any(c.isupper() for c in token[1:]) or token.isupper():
        return token
    return FAMILY_CASE.get(token.lower(), token[:1].upper() + token[1:])


def parse_name(name: str) -> tuple[str, str, str]:
    """Return (family, version, release_label) parsed from a model repo name."""
    stem = name
    if "_" in stem.split("-")[0]:  # bartowski style "Qwen_Qwen3-32B" -> "Qwen3-32B"
        stem = stem.split("_", 1)[1]
    previous = None
    while previous != stem:  # strip quantization suffixes ("-GGUF", "-AWQ", "-Q4_K_M")
        previous = stem
        stem = QUANT_SUFFIX.sub("", stem)
    tokens = [t for t in re.split(r"[-_ ]+", stem) if t]
    family_tokens: list[str] = []
    version = ""
    rest: list[str] = []
    for index, token in enumerate(tokens):
        if version:
            rest.append(token)
            continue
        glued = GLUED.match(token)
        if glued and not SIZE.match(token) and not family_tokens and len(glued.group(1)) > 1:
            family_tokens.append(glued.group(1))
            version = glued.group(2)
            continue
        if SIZE.match(token) or DATE.match(token):
            rest.append(token)
            continue
        if VERSION.match(token) and (family_tokens or index > 0):
            version = token[1:] if token[:1] == "v" and token[1:2].isdigit() else token
            continue
        if rest:
            rest.append(token)
        else:
            family_tokens.append(token)
    if not family_tokens:
        family_tokens = tokens[:1] or [name]
        rest = [t for t in rest if t not in family_tokens]
    family = " ".join(_case(t) for t in family_tokens)
    label_tokens = []
    for t in rest:
        if SIZE.match(t):
            label_tokens.append(t[:-1] + "B" if t[-1].lower() == "b" else t)
        else:
            label_tokens.append(t)
    label = " ".join(label_tokens) or "base"
    return family, version, label


def base_from_tags(tags: list[str] | None) -> tuple[str | None, str | None]:
    """Find `base_model:<relation>:<id>` (preferred) or `base_model:<id>` in Hub tags."""
    best = (None, None)
    for tag in tags or []:
        if not isinstance(tag, str) or not tag.startswith("base_model:"):
            continue
        parts = tag.split(":")
        if len(parts) == 3 and "/" in parts[2]:
            return parts[2], parts[1]
        if len(parts) == 2 and "/" in parts[1] and best[0] is None:
            best = (parts[1], None)
    return best


def base_from_card(card: dict | None) -> str | None:
    if not isinstance(card, dict):
        return None
    value = card.get("base_model")
    if isinstance(value, list):
        value = value[0] if len(value) == 1 else None
    return value if isinstance(value, str) and value.count("/") == 1 else None


def quant_of(repo_id: str, tags: list[str] | None, files: list[dict], torch_dtype: str | None) -> tuple[str, list[str]]:
    lowered = {t.lower() for t in tags or [] if isinstance(t, str)}
    kind = None
    for tag, label in QUANT_TAGS.items():
        if tag in lowered:
            kind = label
            break
    name = repo_id.split("/")[-1].lower()
    if kind is None:
        for tag, label in QUANT_TAGS.items():
            if re.search(rf"(^|[-_.]){re.escape(tag)}($|[-_.])", name):
                kind = label
                break
    if kind is None and any(f["path"].lower().endswith(".gguf") for f in files):
        kind = "GGUF"
    groups = weight_groups(files) if files else {"variants": []}
    if kind == "GGUF":
        levels = [v["name"] for v in groups["variants"] if v["name"] not in {"gguf"}]
        return kind, levels or ["GGUF"]
    if kind:
        return kind, [kind]
    dtype = (torch_dtype or "").lower()
    label = {"bfloat16": "BF16", "float16": "FP16", "float32": "FP32"}.get(dtype)
    return "original", [label] if label else []


FAMILY_LAB = {"Llama": "meta-llama", "Qwen": "Qwen", "Gemma": "google", "Mistral": "mistralai",
              "Mistral Small": "mistralai", "Mixtral": "mistralai", "Phi": "microsoft", "DeepSeek": "deepseek-ai",
              "Granite": "ibm-granite", "OLMo": "allenai", "SmolLM": "HuggingFaceTB", "GPT OSS": "openai",
              "Kimi": "moonshotai", "GLM": "zai-org", "Nemotron": "nvidia"}


def _infer_base(name: str) -> str | None:
    """Quantizer naming conventions: bartowski 'Org_Model-GGUF' → 'Org/Model'; unsloth 'Model-GGUF' → '<lab>/Model'."""
    stem, previous = name, None
    while previous != stem:
        previous = stem
        stem = QUANT_SUFFIX.sub("", stem)
    head = stem.split("-")[0]
    if "_" in head:
        org, rest = stem.split("_", 1)
        candidate = f"{org}/{rest}"
        if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*/[A-Za-z0-9][A-Za-z0-9._-]*", candidate):
            return candidate
    family, _, _ = parse_name(stem)
    lab = FAMILY_LAB.get(family)
    return f"{lab}/{stem}" if lab and stem != name else None


def classify(
    repo_id: str,
    *,
    tags: list[str] | None = None,
    card: dict | None = None,
    files: list[dict] | None = None,
    torch_dtype: str | None = None,
    override: dict | None = None,
) -> Taxon:
    files = files or []
    owner, name = repo_id.split("/", 1)
    base, relation = base_from_tags(tags)
    source = "hub" if base else "name"
    if base is None:
        base = base_from_card(card)
        source = "card" if base else "name"
    if base:
        try:
            validate_repo_id(base)
        except LayoutError:
            base, relation, source = None, None, "name"
    if base and base.lower() == repo_id.lower():
        base, relation = None, None
    if base is None and owner in QUANTIZERS:
        inferred = _infer_base(name)
        if inferred:
            base, relation, source = inferred, "quantized", "name"
    release_id = base if base and relation in (None, "quantized") else repo_id
    if base and relation is None and (owner in QUANTIZERS or QUANT_SUFFIX.search(name)):
        relation = "quantized"
        release_id = base
    if base and relation in ("finetune", "adapter", "merge"):
        release_id = repo_id  # a fine-tune is its own release; lineage is still recorded
    rel_owner, rel_name = release_id.split("/", 1)
    family, version, label = parse_name(rel_name)
    lab = rel_owner if not (rel_owner in QUANTIZERS and base is None) else owner
    kind, levels = quant_of(repo_id, tags, files, torch_dtype)
    taxon = Taxon(lab=lab, lab_name=lab_name(lab), family=family, version=version, release_id=release_id,
                  release_label=label, quant_kind=kind, quant_levels=levels, base_relation=relation if base else None,
                  source=source, base_model=base)
    if override:
        for key in ("lab", "family", "version", "release_id", "release_label"):
            if override.get(key):
                setattr(taxon, key, str(override[key])[:120])
        taxon.lab_name = lab_name(taxon.lab)
        taxon.source = "manual"
    return taxon


# Offline inputs ------------------------------------------------------------------------------------


def front_matter(readme_text: str) -> dict:
    if not readme_text.startswith("---"):
        return {}
    end = readme_text.find("\n---", 3)
    if end == -1:
        return {}
    try:
        header = readme_text[3:end]
        # Classification only needs literal metadata, never YAML aliases or merge expansion.
        if any(isinstance(token, yaml.tokens.AliasToken) for token in yaml.scan(header)):
            return {}
        data = yaml.safe_load(header)
    except (yaml.YAMLError, ValueError, RecursionError):
        return {}
    return data if isinstance(data, dict) else {}


def offline_inputs(payload_dir: Path, manifest_files: list[dict]) -> dict:
    """Read the archived README front matter and config.json (bounded) for classification."""
    card: dict = {}
    dtype = None
    names = {f["path"].lower(): f["path"] for f in manifest_files}
    readme = names.get("readme.md")
    if readme:
        try:
            with open_regular(safe_child(payload_dir, readme)) as handle:
                card = front_matter(handle.read(128 * 1024).decode("utf-8", errors="replace"))
        except (OSError, LayoutError):
            card = {}
    config = names.get("config.json")
    if config:
        try:
            with open_regular(safe_child(payload_dir, config)) as handle:
                data = json.loads(handle.read(512 * 1024).decode("utf-8", errors="replace"))
            dtype = data.get("torch_dtype") or (data.get("text_config") or {}).get("torch_dtype")
        except (OSError, ValueError, AttributeError, RecursionError):
            dtype = None
    tags = card.get("tags") if isinstance(card.get("tags"), list) else []
    if card.get("library_name") == "gguf":
        tags = [*tags, "gguf"]
    return {"card": card, "tags": [t[:256] for t in tags[:80] if isinstance(t, str)], "torch_dtype": dtype if isinstance(dtype, str) else None}
