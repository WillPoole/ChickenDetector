from datetime import datetime, timedelta

import cv2
import numpy as np

from chickendetector.capture import CameraOffline, Frame, MotionGate, file_frames
from chickendetector.config import CameraConfig, Config
from chickendetector.dashboard import create_app
from chickendetector.monitor import Monitor
from chickendetector.notify import EmailSMTP, Notifier, TwilioSMS, sms_text
from chickendetector.rules import Alert
from chickendetector.schema import Observation
from chickendetector.store import Store
from conftest import finding, issue, make_obs


# ---------------------------------------------------------------- fakes
class FakeMessages:
    def __init__(self):
        self.sent = []

    def create(self, body, from_, to):
        self.sent.append((to, body))


class FakeTwilio:
    def __init__(self):
        self.messages = FakeMessages()


class FakeSMTP:
    instances = []

    def __init__(self, host, port, timeout=None):
        self.sent, self.logged_in, self.tls = [], False, False
        FakeSMTP.instances.append(self)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def starttls(self, context=None):
        self.tls = True

    def login(self, u, p):
        self.logged_in = True

    def send_message(self, msg):
        self.sent.append(msg)


class FakeAnalyzer:
    def __init__(self, routine: list[Observation], confirm: Observation | None = None):
        self.routine = list(routine)
        self.confirm_result = confirm
        self.confirm_calls = 0

    def analyze(self, frame):
        return self.routine.pop(0) if self.routine else make_obs()

    def confirm(self, frames):
        self.confirm_calls += 1
        return self.confirm_result


def frame_at(ts, value=100):
    return Frame(ts, np.full((120, 160, 3), value, np.uint8), 1.0)


def make_monitor(tmp_path, analyzer):
    cfg = Config()
    cfg.storage.data_dir = tmp_path / "data"
    cfg.storage.notes_dir = tmp_path / "notes"
    store = Store(cfg.storage.data_dir, cfg.storage.notes_dir)
    sms = TwilioSMS("sid", "tok", "+100", ["+200"], client=FakeTwilio())
    FakeSMTP.instances.clear()
    email = EmailSMTP("smtp.test", 587, "u", "p", "from@test", ["to@test"], smtp_factory=FakeSMTP)
    return Monitor(cfg, store, analyzer, Notifier(sms, email)), store, sms


# ---------------------------------------------------------------- notify
def test_sms_text_is_short_and_flags_urgent():
    a = Alert("k", "urgent", "Water empty (0%)", "x" * 1000, datetime(2026, 12, 18, 7, 5))
    text = sms_text(a, "http://pc:8080")
    assert len(text) <= 300 and text.startswith("URGENT Coop 07:05") and text.endswith("http://pc:8080")


def test_email_attaches_frame(tmp_path):
    img = tmp_path / "f.jpg"
    img.write_bytes(b"\xff\xd8jpeg")
    FakeSMTP.instances.clear()
    e = EmailSMTP("h", 587, "u", "p", "a@x", ["b@x"], smtp_factory=FakeSMTP)
    assert e.send(Alert("k", "watch", "Feed low", "Top up", datetime.now(), str(img)))
    msg = FakeSMTP.instances[0].sent[0]
    assert msg["Subject"] == "[Coop WATCH] Feed low"
    assert [p.get_filename() for p in msg.iter_attachments()] == ["f.jpg"]
    assert FakeSMTP.instances[0].tls and FakeSMTP.instances[0].logged_in


# ---------------------------------------------------------------- schema
def test_observation_schema_converts_for_structured_outputs():
    from anthropic.lib._parse._transform import to_json_output_format  # what parse() uses

    fmt = to_json_output_format(Observation)
    assert fmt["type"] == "json_schema"
    props = fmt["schema"]["properties"]
    assert {"feed_level_pct", "eggs_visible", "health_findings", "practice_issues"} <= set(props)


def test_observation_round_trips_json():
    obs = make_obs(health=[finding()], practice=[issue()])
    assert Observation.model_validate_json(obs.model_dump_json()) == obs
    assert obs.worst_severity() == "watch"


# ---------------------------------------------------------------- monitor
def test_pipeline_stores_alerts_and_texts(tmp_path, t0):
    analyzer = FakeAnalyzer([make_obs(feed=60, eggs=1), make_obs(water=2)])
    monitor, store, sms = make_monitor(tmp_path, analyzer)
    monitor.process(frame_at(t0))
    monitor.process(frame_at(t0 + timedelta(minutes=1)))

    alerts = store.recent_alerts()
    assert [a["title"] for a in alerts] == ["Water empty (2%)"]
    assert alerts[0]["sent_sms"] == 1 and alerts[0]["sent_email"] == 1
    assert "URGENT" in sms.client.messages.sent[0][1]
    assert store.day_summary(t0.date()).peak_eggs_seen == 1


def test_urgent_health_is_confirmed_before_alerting(tmp_path, t0):
    urgent = make_obs(health=[finding("dead_bird", "urgent")])
    downgraded = make_obs(health=[finding("lying_down_unusually", "info")])
    analyzer = FakeAnalyzer([urgent], confirm=downgraded)
    monitor, store, _ = make_monitor(tmp_path, analyzer)
    obs = monitor.process(frame_at(t0))
    assert analyzer.confirm_calls == 1
    assert obs.health_findings[0].sign == "lying_down_unusually"
    assert store.recent_alerts() == []


def test_confirmed_urgent_health_alerts(tmp_path, t0):
    urgent = make_obs(health=[finding("dead_bird", "urgent")])
    monitor, store, _ = make_monitor(tmp_path, FakeAnalyzer([urgent], confirm=urgent))
    monitor.process(frame_at(t0))
    assert [a["key"] for a in store.recent_alerts()] == ["health:dead_bird"]


def test_offline_event_alerts_once(tmp_path, t0):
    monitor, store, _ = make_monitor(tmp_path, FakeAnalyzer([]))
    since = datetime.now() - timedelta(minutes=10)
    monitor.offline(CameraOffline(since))
    monitor.offline(CameraOffline(since))
    assert [a["key"] for a in store.recent_alerts()] == ["camera:offline"]


def test_day_rollover_writes_note_and_emails_digest(tmp_path, t0):
    analyzer = FakeAnalyzer([make_obs(eggs=3, practice=[issue()]), make_obs()])
    monitor, store, _ = make_monitor(tmp_path, analyzer)
    monitor.process(frame_at(t0))
    monitor.process(frame_at(t0 + timedelta(days=1)))
    note = (tmp_path / "notes" / "2026-12-18.md").read_text()
    assert "Eggs: about 3" in note and "wet bedding" in note
    subjects = [m["Subject"] for s in FakeSMTP.instances for m in s.sent]
    assert any(s.startswith("Coop daily notes") for s in subjects)


def test_egg_collection_counts_toward_estimate(tmp_path, t0):
    store = Store(tmp_path / "d", tmp_path / "n")
    store.add_observation(t0, make_obs(eggs=2), None)
    store.add_egg_collection(t0.replace(hour=12), 5)
    assert store.day_summary(t0.date()).egg_estimate == 5


# ---------------------------------------------------------------- capture
def test_motion_gate_respects_intervals(t0):
    g = MotionGate(threshold=0.02, sample_interval_s=60, idle_interval_s=600)
    still = np.full((120, 160, 3), 100, np.uint8)
    moved = still.copy()
    moved[:, :80] = 255
    assert g.check(still, t0) is not None                          # first frame
    assert g.check(moved, t0 + timedelta(seconds=30)) is None      # too soon
    assert g.check(still, t0 + timedelta(seconds=90)) is None      # nothing moved
    assert g.check(moved, t0 + timedelta(seconds=120)) is not None # activity
    assert g.check(moved, t0 + timedelta(seconds=800)) is not None # idle refresh


def test_file_frames_samples_by_video_time(tmp_path, t0):
    path = str(tmp_path / "clip.avi")
    w = cv2.VideoWriter(path, cv2.VideoWriter_fourcc(*"MJPG"), 10, (160, 120))
    for i in range(10 * 30):  # 30 s of video at 10 fps, a moving square
        img = np.zeros((120, 160, 3), np.uint8)
        x = (i * 3) % 140
        img[40:80, x:x + 20] = 255
        w.write(img)
    w.release()
    cfg = CameraConfig(sample_interval_s=10, idle_interval_s=10, motion_threshold=0.0)
    frames = list(file_frames(path, cfg, t0))
    assert [int((f.timestamp - t0).total_seconds()) for f in frames] == [0, 10, 20]


# ---------------------------------------------------------------- dashboard
def test_dashboard_status_and_egg_logging(tmp_path, t0):
    store = Store(tmp_path / "d", tmp_path / "n")
    fp = store.save_frame(datetime.now(), b"\xff\xd8jpeg")
    store.add_observation(datetime.now(), make_obs(feed=40, eggs=1), fp)
    client = create_app(store).test_client()
    st = client.get("/api/status").get_json()
    assert st["latest"]["feed_pct"] == 40 and st["today"]["egg_estimate"] == 1
    assert client.get("/frame/latest").status_code == 200
    assert client.post("/eggs", data={"count": "4"}).status_code == 302
    assert client.get("/api/status").get_json()["today"]["egg_estimate"] == 4
    assert client.post("/eggs", data={"count": "abc"}).status_code == 400
    assert b"Coop monitor" in client.get("/").data
