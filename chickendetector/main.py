"""Command-line entry point."""

from __future__ import annotations

import argparse
import logging
import sys
import time
from datetime import date, datetime

from .config import load_config


def _build(cfg, need_analyzer: bool = True):
    from .analyzer import Analyzer
    from .monitor import Monitor
    from .notify import Notifier
    from .store import Store

    store = Store(cfg.storage.data_dir, cfg.storage.notes_dir)
    notifier = Notifier.from_env(cfg.dashboard.public_url)
    analyzer = Analyzer(cfg.analysis, cfg.flock) if need_analyzer else None
    return store, notifier, Monitor(cfg, store, analyzer, notifier)


def cmd_run(cfg, args) -> None:
    from .capture import live_frames
    from .dashboard import start_in_background

    store, _, monitor = _build(cfg)
    if not args.no_dashboard:
        start_in_background(store, cfg.dashboard.host, cfg.dashboard.port)
        logging.info("Dashboard on http://%s:%d", cfg.dashboard.host, cfg.dashboard.port)
    logging.info("Watching %s (Ctrl+C to stop)", cfg.camera.url)
    try:
        monitor.run(live_frames(cfg.camera))
    except KeyboardInterrupt:
        logging.info("Stopping; writing today's note")
        store.write_daily_note(date.today())


def cmd_analyze(cfg, args) -> None:
    from .capture import file_frames

    store, _, monitor = _build(cfg)
    if args.interval:
        cfg.camera.sample_interval_s = args.interval
        cfg.camera.idle_interval_s = max(args.interval, cfg.camera.idle_interval_s)
    start = datetime.fromisoformat(args.start) if args.start else datetime.now()
    monitor.run(file_frames(args.video, cfg.camera, start))
    path = store.write_daily_note(start.date())
    print(f"Done. Notes written to {path}")


def cmd_test_alert(cfg, args) -> None:
    from .rules import Alert

    store, notifier, _ = _build(cfg, need_analyzer=False)
    alert = Alert("test", "watch", "Test alert", "ChickenDetector alerts are working.", datetime.now())
    sms, email = notifier.dispatch(alert, want_sms=True, want_email=True)
    print(f"SMS sent: {sms}   Email sent: {email}")
    if not (sms or email):
        sys.exit(1)


def cmd_notes(cfg, args) -> None:
    from .store import Store

    store = Store(cfg.storage.data_dir, cfg.storage.notes_dir)
    day = date.fromisoformat(args.day) if args.day else date.today()
    path = store.write_daily_note(day)
    print(path.read_text(encoding="utf-8"))


def cmd_dashboard(cfg, args) -> None:
    from .dashboard import start_in_background
    from .store import Store

    store = Store(cfg.storage.data_dir, cfg.storage.notes_dir)
    start_in_background(store, cfg.dashboard.host, cfg.dashboard.port)
    print(f"Dashboard on http://{cfg.dashboard.host}:{cfg.dashboard.port} (Ctrl+C to stop)")
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        pass


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="chickendetector", description="Live coop camera monitor.")
    p.add_argument("-c", "--config", default="config.yaml", help="path to config.yaml")
    p.add_argument("-v", "--verbose", action="store_true")
    sub = p.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("run", help="watch the live camera, take notes and send alerts")
    r.add_argument("--no-dashboard", action="store_true")
    r.set_defaults(func=cmd_run)

    a = sub.add_parser("analyze", help="analyse a recorded video file (for testing)")
    a.add_argument("video")
    a.add_argument("--interval", type=float, help="seconds of video between analysed frames")
    a.add_argument("--start", help="wall-clock time the video starts, e.g. 2026-12-18T08:00")
    a.set_defaults(func=cmd_analyze)

    t = sub.add_parser("test-alert", help="send a test text message and email")
    t.set_defaults(func=cmd_test_alert)

    n = sub.add_parser("notes", help="print (and write) the daily notes")
    n.add_argument("day", nargs="?", help="YYYY-MM-DD, default today")
    n.set_defaults(func=cmd_notes)

    d = sub.add_parser("dashboard", help="serve the dashboard only")
    d.set_defaults(func=cmd_dashboard)

    args = p.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s", datefmt="%H:%M:%S")
    if args.verbose:
        for noisy in ("httpx", "httpcore", "anthropic", "twilio"):
            logging.getLogger(noisy).setLevel(logging.INFO)
    cfg = load_config(args.config)
    args.func(cfg, args)


if __name__ == "__main__":
    main()
