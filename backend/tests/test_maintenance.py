from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from llm_ark import maintenance
from llm_ark.maintenance import Schedule, window


def test_utc_windows_overnight_and_monthly():
    sunday = datetime(2026, 12, 13, 23, tzinfo=UTC)
    weekly = Schedule(frequency="weekly", hour=23, hours=3)
    assert window(weekly, sunday + timedelta(hours=2)) == ("weekly-2026-12-13", True)
    assert window(weekly, sunday + timedelta(hours=3))[1] is False
    assert window(Schedule(frequency="monthly", day=15, hour=22), sunday) == ("monthly-2026-11-15", True)


def test_sweep_resume_pause_once_per_period(ready_ark, toy_repo, hub):
    ark = ready_ark
    ark.archive("acme/toy-llm")
    hub.requests.clear()
    sup = ark.state.supervisor
    sup.stop()
    now = datetime(2026, 12, 13, 2, tzinfo=UTC)
    db = sup.db
    db.set_setting("schedule", {"frequency": "weekly"})
    status = sup.storage(refresh=True)
    maintenance.tick(sup, status, now)
    job_id = db.get_setting("sweep")["job"]
    assert not hub.requests
    db.set_setting("schedule", {"frequency": "weekly", "paused": True})
    assert sup._next_job(status) is None
    maintenance.tick(sup, status, now)
    assert db.get_setting("sweep")["job"] == job_id
    db.set_setting("schedule", {"frequency": "weekly"})
    db.execute("UPDATE jobs SET state='succeeded', result=? WHERE id=?", ('{"verify":{"ok":true}}', job_id))
    maintenance.tick(sup, status, now)
    assert db.get_setting("sweep")["checked"] == 1 and db.get_setting("sweep")["finished"]
    maintenance.tick(sup, status, now + timedelta(days=1))
    assert db.one("SELECT COUNT(*) FROM jobs WHERE kind='verify'")[0] == 1
    maintenance.tick(sup, status, now + timedelta(days=7))
    assert db.one("SELECT COUNT(*) FROM jobs WHERE kind='verify'")[0] == 2


def test_alert_destination_is_operator_only(ready_ark, dirs):
    ark = ready_ark
    state = ark.state
    assert ark.req("PUT", "/api/maintenance", json={"discord": True}).status_code == 409
    assert ark.req("PUT", "/api/maintenance", json={"hour": 24}).status_code >= 400
    assert ark.req("PUT", "/api/maintenance", json={"url": "https://ntfy.sh/topic"}).status_code >= 400
    secret = dirs["config"] / "secrets/ntfy_url"
    secret.parent.mkdir(exist_ok=True)
    secret.write_text("https://ntfy.sh@other.example/secret")
    assert not maintenance.destination(state.settings, "ntfy")
    secret.write_text("https://ntfy.sh/secret-topic")
    assert maintenance.destination(state.settings, "ntfy")
    assert "secret-topic" not in ark.get("/api/maintenance").text


def test_space_and_integrity_alerts(ready_ark, dirs, toy_repo):
    ark = ready_ark
    first, _ = ark.archive("acme/toy-llm")
    r = ark.req("PUT", "/api/maintenance", json={"unraid": True})
    assert r.status_code == 200
    path = dirs["archive"] / "snapshots/acme/toy-llm" / first["resolved_commit"] / "models/acme/toy-llm/config.json"
    path.unlink()
    done = ark.run_job("verify", "acme/toy-llm", first["resolved_commit"])
    assert not done["result"]["verify"]["ok"]
    sup = ark.state.supervisor
    sup.stop()
    for _ in range(2):
        maintenance.tick(sup, SimpleNamespace(can_read=True, total_bytes=100, free_bytes=2))
    alerts = ark.get("/api/maintenance").json()["alerts"]
    assert len(alerts) == 2 and "free" in alerts[0]["message"] and "Integrity" in alerts[1]["message"]
    assert len(list((dirs["config"] / "notifications").glob("*.txt"))) == 2


def test_followed_model_removed_alert_once(ready_ark, toy_repo):
    ark = ready_ark
    ark.archive("acme/toy-llm")
    assert ark.req("PUT", "/api/labs/acme/follow").status_code == 200
    toy_repo.removed = True
    for _ in range(2):
        assert ark.post("/api/models/acme/toy-llm/check-upstream").json()["state"] == "gone"
    events = ark.get("/api/maintenance").json()["alerts"]
    assert len(events) == 1 and "no longer listed" in events[0]["message"]


def test_mock_delivery_never_exposes_destinations(ready_ark, dirs, monkeypatch):
    state = ready_ark.state
    secret = dirs["config"] / "secrets"
    secret.mkdir(exist_ok=True)
    (secret / "ntfy_url").write_text("https://ntfy.sh/unit-test-private")
    (secret / "discord_url").write_text("https://discord.com/api/webhooks/123/unit-test-private")
    messages = []

    class Connection:
        def __init__(self, host, timeout):
            self.host = host

        def request(self, method, path, body, headers):
            messages.append((self.host, path, body))

        def getresponse(self):
            return SimpleNamespace(status=204 if self.host == "discord.com" else 503)

        def close(self):
            pass

    monkeypatch.setattr(maintenance.http.client, "HTTPSConnection", Connection)
    assert ready_ark.req("PUT", "/api/maintenance", json={"discord": True, "ntfy": True}).status_code == 200
    maintenance.notify(state.db, state.settings, "Test alert")
    result = ready_ark.get("/api/maintenance")
    assert result.json()["alerts"][0]["failed"] == ["ntfy"]
    assert "unit-test-private" not in result.text
    assert len(messages) == 2 and all(b"Test alert" in msg[2] for msg in messages)


def test_live_scheduler_queues_and_finishes_verification(ready_ark, toy_repo):
    import time

    now = datetime.now(UTC)
    ready_ark.archive("acme/toy-llm")
    r = ready_ark.req("PUT", "/api/maintenance", json={"frequency": "weekly", "weekday": now.weekday(),
                                                        "hour": now.hour, "hours": 24})
    assert r.status_code == 200
    for _ in range(100):
        sweep = ready_ark.state.db.get_setting("sweep", {})
        if sweep.get("finished"):
            break
        time.sleep(0.1)
    assert sweep["checked"] == 1 and sweep["issues"] == 0
    assert ready_ark.state.db.one("SELECT state FROM jobs WHERE kind='verify'")[0] == "succeeded"
