"""Static checks on the Unraid template, Compose file, Dockerfile and CI workflows."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]


def test_unraid_template_is_well_formed_and_safe():
    tree = ET.parse(ROOT / "unraid" / "llm-ark.xml")
    c = tree.getroot()
    assert c.tag == "Container" and c.get("version") == "2"
    text = {child.tag: (child.text or "").strip() for child in c}
    for required in ("Name", "Repository", "Network", "Privileged", "WebUI", "Overview", "Project", "Support", "Icon",
                     "TemplateURL", "Category"):
        assert text.get(required), required
    assert text["Network"] == "bridge"
    assert text["Privileged"] == "false"
    assert not text["Repository"].endswith(":latest"), "pin an image tag"
    configs = [cfg.attrib for cfg in c.findall("Config")]
    ports = [cfg for cfg in configs if cfg["Type"] == "Port"]
    webui_port = re.search(r"\[PORT:(\d+)\]", text["WebUI"]).group(1)
    assert any(p["Target"] == webui_port for p in ports), "WebUI must use the mapped container port"
    paths = {cfg["Target"]: cfg for cfg in configs if cfg["Type"] == "Path"}
    assert paths["/config"]["Default"] == "/mnt/user/appdata/llm-ark"
    assert paths["/archive"]["Default"] == "/mnt/user/ModelArchive"
    assert paths["/config"]["Required"] == "true" and paths["/archive"]["Required"] == "true"
    extra = text.get("ExtraParams", "")
    for flag in ("--read-only", "--cap-drop=ALL", "no-new-privileges", "--user 99:100", "--tmpfs /tmp"):
        assert flag in extra, flag
    for bad in ("--privileged", "docker.sock", "--network=host", "--net=host", "--gpus"):
        assert bad not in extra
    assert (ROOT / "unraid" / "icon.png").stat().st_size > 1000


def test_compose_binds_loopback_and_hardens():
    compose = yaml.safe_load((ROOT / "compose.yaml").read_text())
    svc = compose["services"]["llm-ark"]
    assert all(str(p).startswith("127.0.0.1:") for p in svc["ports"])
    assert svc["read_only"] is True
    assert svc["cap_drop"] == ["ALL"]
    assert "no-new-privileges:true" in svc["security_opt"]
    assert "privileged" not in svc and svc.get("network_mode") != "host"
    mounts = [v.split(":")[-1] for v in svc["volumes"]]
    assert mounts == ["/config", "/archive"]
    assert not any("docker.sock" in v for v in svc["volumes"])


def test_dockerfile_pins_and_runs_unprivileged():
    text = (ROOT / "Dockerfile").read_text()
    for arg in ("NODE_IMAGE", "PYTHON_IMAGE", "UV_IMAGE"):
        assert re.search(rf"ARG {arg}=\S+@sha256:[0-9a-f]{{64}}", text), arg
    assert re.search(r"^USER 99:100$", text, re.M)
    assert "HEALTHCHECK" in text and "/api/health" in text
    assert "--locked" in text and "npm ci" in text


def test_ci_actions_pinned_to_full_sha_and_least_privilege():
    for wf in (ROOT / ".github" / "workflows").glob("*.yml"):
        body = wf.read_text()
        for uses in re.findall(r"uses:\s*([^\s#]+)", body):
            assert re.fullmatch(r"[\w.-]+/[\w./-]+@[0-9a-f]{40}", uses), f"{wf.name}: {uses} not pinned to a SHA"
        data = yaml.safe_load(body)
        assert "permissions" in data, f"{wf.name} must declare top-level permissions"
    release = yaml.safe_load((ROOT / ".github" / "workflows" / "release.yml").read_text())
    triggers = release[True] if True in release else release["on"]
    assert list(triggers) == ["push"], "release must not run on pull requests"


def test_community_apps_profile_and_release():
    import tomllib

    from llm_ark import __version__

    profile = ET.parse(ROOT / "ca_profile.xml").getroot()
    assert profile.tag == "CommunityApplications"
    assert profile.findtext("Profile", "").strip()
    template = ET.parse(ROOT / "unraid/llm-ark.xml").getroot()
    assert profile.findtext("Icon") == template.findtext("Icon")
    assert profile.findtext("WebPage") == template.findtext("Project")
    assert "MIT License" in (ROOT / "LICENSE").read_text()
    config = {node.get("Target"): node for node in template.findall("Config")}
    assert config["/import"].get("Mode") == "ro" and config["/import"].get("Required") == "false"
    assert config["/export"].get("Mode") == "rw" and config["/export"].get("Required") == "false"
    assert template.findtext("TemplateURL").endswith("/main/unraid/llm-ark.xml")
    image = template.findtext("Repository")
    assert image == yaml.safe_load((ROOT / "compose.yaml").read_text())["services"]["llm-ark"]["image"]
    assert image.endswith(":" + __version__)
    assert tomllib.loads((ROOT / "backend/pyproject.toml").read_text())["project"]["version"] == __version__
    overlay = yaml.safe_load((ROOT / "compose.collections.yaml").read_text())["services"]["llm-ark"]
    imports, exports = overlay["volumes"]
    assert imports["target"] == "/import" and imports["read_only"]
    assert exports["target"] == "/export" and not exports.get("read_only")
    assert not any(v["bind"]["create_host_path"] for v in (imports, exports))
