# ChickenDetector

Watches a live coop camera and:

- **keeps daily notes** on feed level, water level, egg production and flock health;
- **spots health problems as they happen**: lethargy, hunched or fluffed posture, limping, eye or nasal discharge, gasping, pale combs, bloody droppings, wounds, pecking injuries, egg-binding stance, a bird down;
- **flags poor practice**: empty feeder or waterer, dirty water, wet bedding, droppings build-up, overcrowding, eggs left too long, floor eggs, spilled feed, a door open at night, predator or rodent signs;
- **texts you live** (SMS through Twilio) and **emails you** with the camera frame attached.

Frames are analysed by Claude's vision model (`claude-opus-5-5` by default). A cheap local motion check means only frames where something changed are sent. When a frame shows an urgent health sign, the program re-checks the last few frames at higher effort before alerting you, so one blurry frame does not wake you at 3am.

> ⚠️ These are AI observations from camera images, **not a veterinary diagnosis**. Always check a bird by hand, and call a vet for anything urgent.

## How it works

```
RTSP camera ─► capture (motion gate) ─► Claude vision ─► SQLite + daily notes
                                              │
                                              ▼
                                  rules (thresholds, repeats, cooldown)
                                              │
                                 ┌────────────┴────────────┐
                                 ▼                         ▼
                            SMS (Twilio)              Email (SMTP)
```

| When | Alert | Channel |
|---|---|---|
| Water or feed ≤ 5% | urgent | text + email |
| Water or feed below 20% | watch | text + email |
| Urgent health sign, confirmed on re-check | urgent | text + email |
| The same 'watch' health sign seen 3× in 30 min | watch | text + email |
| Urgent poor practice (e.g. door open at night) | urgent | text + email |
| Other poor practice seen in 2 checks in a row | watch | text + email |
| No eggs seen by 17:00 | watch | text + email |
| Camera offline for more than 5 min | urgent | text + email |

The same alert is not repeated for 2 hours. Between 22:00 and 06:00 only urgent alerts are texted; the rest go by email. Every threshold is configurable in `config.yaml`.

## Setup (Windows, Mac or Linux)

1. **Install Python 3.10+**, then, in this folder:
   ```bash
   python -m venv .venv
   # Windows: .venv\Scripts\activate    Mac/Linux: source .venv/bin/activate
   pip install -e .
   ```
2. **Configure**:
   ```bash
   cp config.example.yaml config.yaml   # camera URL, flock size, thresholds
   cp .env.example .env                 # keys and passwords
   ```
   - **Camera:** put your camera's RTSP URL in `config.yaml`; it is usually in the camera app's settings. You can test it first in VLC (Media → Open Network Stream).
   - **Claude:** run `ant auth login` once (browser sign-in), or set `ANTHROPIC_API_KEY` in `.env` (key from console.anthropic.com).
   - **Text messages:** create a Twilio account, get a phone number, and fill in the `TWILIO_*` values and `ALERT_SMS_TO`. Separate several numbers with commas.
   - **Email:** fill in the `SMTP_*` values. For Gmail, use an App Password.
3. **Check alerts work:** `python -m chickendetector test-alert`. You should get a text and an email.
4. **Try it on a recording** before going live: `python -m chickendetector analyze coop.mp4 --interval 30`
5. **Go live:** `python -m chickendetector run`, then open the dashboard at http://127.0.0.1:8080.

## Commands

| Command | What it does |
|---|---|
| `run` | Watch the live camera, keep notes and send alerts, with the dashboard |
| `analyze VIDEO` | Analyse a recorded clip (`--interval` sets seconds between frames, `--start` sets the clip's clock time) |
| `test-alert` | Send a test text and email |
| `notes [YYYY-MM-DD]` | Write and print the daily notes |
| `dashboard` | Serve the dashboard only |

Daily notes are written to `notes/YYYY-MM-DD.md` and emailed to you at midnight. Analysed frames are kept in `data/frames/` for 14 days.

## Egg counts

The camera only sees eggs that are still in the nest. The daily figure is therefore the highest number seen at once, or the number you log on the dashboard with **Eggs collected**, whichever is larger. Logging collections makes your production records accurate.

## Cost

Each analysed frame is one Claude API call (about 1.6k input tokens for the image). At the default settings (one frame a minute while there is activity, at least every 10 minutes when it is quiet), expect roughly **500–900 calls a day, about $3–6 a day** on Claude Opus 5.5. To cut that:
- raise `sample_interval_s` (e.g. 180 s); or
- set `analysis.model` to `claude-sonnet-5-5` (about half the cost) or `claude-haiku-5-5` (much cheaper, less accurate).

## Tips for good results

- Mount the camera so the feeder, the waterer and the nest boxes are all in view, or run several instances with different configs.
- A camera with IR night vision lets it keep watching after dark; the program skips frames that are too dark to judge.
- Tell it about your flock in `flock.notes` (breeds, ages, whether you keep a rooster) so it knows what normal looks like.

## Development

```bash
pip install -e ".[dev]"
pytest
```
