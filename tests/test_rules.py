from datetime import datetime, timedelta

from chickendetector.config import AlertConfig
from chickendetector.rules import Alert, RulesEngine, channels_for
from conftest import finding, issue, make_obs


def keys(alerts):
    return [a.key for a in alerts]


def test_normal_frame_raises_nothing(t0):
    assert RulesEngine(AlertConfig()).evaluate(make_obs(), t0) == []


def test_low_and_empty_levels(t0):
    r = RulesEngine(AlertConfig())
    out = r.evaluate(make_obs(feed=15, water=3), t0)
    by_key = {a.key: a for a in out}
    assert by_key["level:feed:low"].severity == "watch"
    assert by_key["level:water:empty"].severity == "urgent"


def test_unknown_level_is_ignored(t0):
    assert RulesEngine(AlertConfig()).evaluate(make_obs(feed=None, water=None), t0) == []


def test_cooldown_dedupes_repeat_alerts(t0):
    r = RulesEngine(AlertConfig(cooldown_minutes=60))
    assert keys(r.evaluate(make_obs(feed=10), t0)) == ["level:feed:low"]
    assert r.evaluate(make_obs(feed=10), t0 + timedelta(minutes=30)) == []
    assert keys(r.evaluate(make_obs(feed=10), t0 + timedelta(minutes=61))) == ["level:feed:low"]


def test_urgent_health_alerts_immediately(t0):
    out = RulesEngine(AlertConfig()).evaluate(make_obs(health=[finding("wound_or_blood", "urgent")]), t0)
    assert [(a.key, a.severity) for a in out] == [("health:wound_or_blood", "urgent")]
    assert "Black hen" in out[0].body


def test_watch_health_needs_repeats_within_window(t0):
    r = RulesEngine(AlertConfig(watch_repeat_count=3, watch_window_minutes=30))
    obs = make_obs(health=[finding("lethargy", "watch")])
    assert r.evaluate(obs, t0) == []
    assert r.evaluate(obs, t0 + timedelta(minutes=10)) == []
    assert keys(r.evaluate(obs, t0 + timedelta(minutes=20))) == ["health:lethargy"]


def test_watch_health_outside_window_does_not_alert(t0):
    r = RulesEngine(AlertConfig(watch_repeat_count=3, watch_window_minutes=30))
    obs = make_obs(health=[finding("lethargy", "watch")])
    for m in (0, 20, 40, 60):  # never three sightings within any 30-minute window
        assert r.evaluate(obs, t0 + timedelta(minutes=m)) == []


def test_practice_issue_must_persist(t0):
    r = RulesEngine(AlertConfig(practice_repeat_count=2))
    assert r.evaluate(make_obs(practice=[issue("wet bedding")]), t0) == []
    out = r.evaluate(make_obs(practice=[issue("Bedding wet")]), t0 + timedelta(minutes=1))
    assert keys(out) == ["practice:bedding wet"]


def test_practice_streak_resets_when_issue_disappears(t0):
    r = RulesEngine(AlertConfig(practice_repeat_count=2))
    r.evaluate(make_obs(practice=[issue()]), t0)
    r.evaluate(make_obs(), t0 + timedelta(minutes=1))
    assert r.evaluate(make_obs(practice=[issue()]), t0 + timedelta(minutes=2)) == []


def test_urgent_practice_is_immediate_and_info_ignored(t0):
    r = RulesEngine(AlertConfig())
    out = r.evaluate(make_obs(practice=[issue("coop door open at night", "urgent"),
                                        issue("a little spilled feed", "info")]), t0)
    assert [(a.title, a.severity) for a in out] == [("Poor practice: coop door open at night", "urgent")]


def test_dark_frame_is_skipped(t0):
    obs = make_obs(feed=0, visible=False)
    assert RulesEngine(AlertConfig()).evaluate(obs, t0) == []


def test_no_eggs_by_cutoff(t0):
    r = RulesEngine(AlertConfig(no_eggs_by="17:00"))
    r.evaluate(make_obs(eggs=0), t0)
    assert r.tick(t0.replace(hour=16)) == []
    assert keys(r.tick(t0.replace(hour=17, minute=5))) == ["eggs:none:2026-12-18"]


def test_eggs_seen_suppresses_no_eggs(t0):
    r = RulesEngine(AlertConfig(no_eggs_by="17:00"))
    r.evaluate(make_obs(eggs=2), t0)
    assert r.tick(t0.replace(hour=18)) == []


def test_camera_offline_after_threshold(t0):
    r = RulesEngine(AlertConfig())
    assert r.camera_offline(t0, t0 + timedelta(seconds=100), 300) == []
    out = r.camera_offline(t0, t0 + timedelta(seconds=400), 300)
    assert keys(out) == ["camera:offline"] and out[0].severity == "urgent"


def test_channels_and_quiet_hours():
    cfg = AlertConfig(sms_on=["urgent", "watch"], email_on=["urgent", "watch"], quiet_hours=["22:00", "06:00"])
    day = datetime(2026, 12, 18, 12, 0)
    night = datetime(2026, 12, 18, 23, 30)
    early = datetime(2026, 12, 19, 5, 0)
    assert channels_for(Alert("k", "watch", "t", "b", day), cfg) == (True, True)
    assert channels_for(Alert("k", "watch", "t", "b", night), cfg) == (False, True)
    assert channels_for(Alert("k", "watch", "t", "b", early), cfg) == (False, True)
    assert channels_for(Alert("k", "urgent", "t", "b", night), cfg) == (True, True)
    assert channels_for(Alert("k", "info", "t", "b", day), cfg) == (False, False)
