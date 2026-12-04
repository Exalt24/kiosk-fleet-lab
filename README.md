# kiosk-fleet-lab

[![CI](https://github.com/Exalt24/kiosk-fleet-lab/actions/workflows/ci.yml/badge.svg)](https://github.com/Exalt24/kiosk-fleet-lab/actions/workflows/ci.yml)

An Android table tablet that runs as a locked kiosk and plays what a master dashboard and each venue's operators send it, including games a customer can pay for from their phone.

![A tablet pairing with a code, showing operator slides with a QR code and an AI-written Taco Tuesday slide, then a game menu and a game](docs/demo.gif)

*The tablet on a 7 inch emulator: it shows its pairing code, an operator activates it, slides arrive, a customer plays a game. Screens from the end-to-end run are in [`docs/screens`](docs/screens).*

**Proof:** `scripts/verify_on_emulator.py` drives a real Android emulator and the real server through 16 steps (pairing, kiosk lock, offline, games, a paid game pass, video, reboot, self-update). The result of the last run is in [`docs/last_run.json`](docs/last_run.json), one run on one machine.

## What it is

A venue puts a cheap Android tablet on each table. An operator at the venue promotes its specials on it, and customers can play a game on it. The company that owns the platform controls every tablet at every venue, and its own advertisements cannot be removed by an operator. This repository is the tablet app, the control server and a small dashboard for that arrangement, written to see which parts are hard before anything bigger is built on them.

It covers the tablet side (kiosk lock, pairing, offline play, self-update, QR codes, pictures and video, two games, paying from a phone) and the fleet side (master and operator roles, targeting, reserved slots, blocking, deactivation, per-business statistics and game revenue, an AI promo slide). Subscriptions are not in it, and payment goes through a stand-in checkout page ([Limits](#limits)).

## What the tablet does

- **Pairs from its own screen.** A new tablet shows a 6 character code and a QR code. The operator types the code or scans it on their phone, and the tablet becomes theirs.
- **Locks itself in.** The app is the tablet's device owner and home app, and it asks Android for lock task mode with every system button turned off. Home, Back and Recents do not leave it.
- **Plays offline.** Slides, pictures, videos and QR codes are saved on the tablet. With the server gone it keeps cycling, queues each impression with its own id and sends the queue when the server returns. The server ignores an id it has seen, so a retry never counts twice.
- **Shows pictures and video.** An operator uploads a PNG, a JPEG or an MP4 of up to 20 MB from the dashboard; the tablet downloads it and plays a video as a silent loop.
- **Lets a customer play.** A touch opens a menu of games (tic-tac-toe against the tablet, a memory match). Nobody touching it for a while returns to the slides by itself. Each play is queued like an impression and counted per game.
- **Takes payment for a game from a phone.** The master sets a price per game. A priced game shows a QR code; the customer's phone opens a pay page; when it is paid the game opens for a timed pass and ends by itself when the pass runs out.
- **Updates itself.** The server publishes a release with its SHA-256. The tablet downloads it, checks the hash and hands it to Android's package installer. A release with a wrong hash is refused.
- **Counts QR scans.** Each slide's QR code points at the server, which counts the scan for that business and tablet, then redirects to the real address.

## What the control side does

- Three roles: the **master** (the platform owner), **operators** (one per business, each seeing only their own business and tablets) and **tablets**.
- A master slide can target one tablet, one business or everyone, and can **reserve a slot** that plays every N slides. An operator's attempt to delete it gets a 404 from the server.
- The master can **block** any operator slide, **deactivate** a tablet, **suspend** an operator or a whole business, switch features (AI, games) per business, **enable, disable and price each game**, and see what every tablet is playing right now.
- Slides have a start and end, days of the week and a daily time window in the tablet's own time zone. The rule is written twice (Python on the server, Java on the tablet) and both are checked against one shared table of cases, [`fixtures/schedule_cases.tsv`](fixtures/schedule_cases.tsv).
- **Type a sentence, get a slide.** `POST /api/operator/slides/generate` sends the sentence to a language model for a title, a line of body text and two colours. The server rejects colours with a contrast ratio under 4.5, draws the slide as a PNG with Pillow and adds it to the operator's playlist. The default model is `openai/gpt-oss-20b` through Groq's API.
- **Statistics per role.** Impressions, touches, QR scans, average view time, plays per game and game pass revenue; the master sees all of it, an operator only their own business.

## Architecture

```mermaid
flowchart LR
  T[Android tablet<br/>kiosk, cache, event queue, games] -- config with ETag, heartbeat, events, purchases --> S[FastAPI server<br/>SQLite]
  P[Customer phone<br/>pay page] -- pays the QR code's purchase --> S
  O[Operator dashboard<br/>phone or laptop] -- slides, uploads, tablets, stats --> S
  M[Master dashboard<br/>platform owner] -- reserve, block, deactivate, target, game prices --> S
  S -- sentence --> A[Language model API]
  S -- release + SHA-256 --> T
```

| Part | Where | Size |
| --- | --- | --- |
| Server (routes, roles, playlist, schedule, AI, rendering, purchases) | `server/kiosk_server/` | about 950 lines of Python |
| Tablet app (no external libraries, built without Gradle) | `android/` | about 1,170 lines of Java |
| Dashboard (one static page, no build step) | `server/kiosk_server/static/dashboard.html` | 144 lines |

The tablet asks for its config with an `If-None-Match` header and gets 304 when nothing changed. Everything a tablet shows is decided on the server, in `playlist.py`, so a rule change never needs a new APK.

## What was hard

- **Kiosk mode that survives a reboot.** Lock task needs a device owner, and a device owner can only be set on a device with no accounts. The home-screen intent filter is what starts the app after a boot; the boot receiver alone was not reliable on the emulator. The run restarts the emulator and checks that the app takes the screen with no launch command.
- **A crash I found by running it.** After a reset the old activity's pending sync still fired against an executor that had been shut down, and the app died with `RejectedExecutionException`. The fix is in `MainActivity.onDestroy` (clear the handler first) and the sync runnable checks `isShutdown`. Found by the kiosk step failing on the emulator, not by a unit test.
- **A stale server answering for mine.** An earlier run's server was still bound to the port and answered the tablet, which looked like random device ids. The run now refuses to start when something already answers on its port.
- **A device owner app cannot be downgraded.** After the update step the emulator holds version 2, so the next run could not install version 1 over it. The run now reads the installed version code and builds the two test releases above it.
- **A payment screen must not stall the sync loop.** Waiting for a customer to pay means polling for minutes. On the tablet's single network thread that would stop heartbeats and event flushes, so the purchase has its own thread and the pass timer runs on the UI thread.

## Run it

You need Python 3.12 or newer. The AI slide needs a Groq key in `GROQ_API_KEY`; everything else works without one.

```
cd server
python -m venv .venv
.venv\Scripts\activate          # macOS and Linux: source .venv/bin/activate
pip install -r requirements.txt
set KIOSK_MASTER_TOKEN=<any token of 16 or more characters>
uvicorn kiosk_server.main:app --port 8800
```

Expected: `Uvicorn running on http://127.0.0.1:8800`. Open `http://127.0.0.1:8800/dashboard`, sign in with that token and add a business. An operator for it is created with `POST /api/master/operators`, which returns the operator's own token once; that token opens the operator view of the same page.

The tablet app needs the Android SDK (build tools 35, platform 36) and a JDK 17 or newer. `android\build.ps1` writes `android\build\kiosk-fleet.apk`, debug signed. To see the whole thing, start an emulator and run `python scripts/verify_on_emulator.py`; it builds both versions of the app, sizes the screen to 1024 by 600, makes the app the device owner and runs the steps below. It needs `ffmpeg` on the path to make the test video.

## Tests

```
cd server
python -m pytest -q
```

147 tests pass: the schedule table, every API rule, video and payment rules, and seeded random worlds that compare the playlist with a plain model of the rules and check the money rules (a pass never restarts, a purchase belongs to one tablet, revenue lands on the business that took it). `python scripts/mutation_check.py` then breaks the server on purpose, one rule at a time (33 changes), and every one of them has to turn a test red. `python scripts/java_tests.py` runs the tablet's schedule rule against the shared table and tic-tac-toe over thousands of random boards.

The emulator run covers what a server test cannot:

| Step | What it checks |
| --- | --- |
| provision | the app becomes the device owner |
| pairing | the code read off the tablet's screen activates it |
| kiosk | still in lock task mode after Home, Back, Recents, Home |
| content | an operator slide and its QR code appear |
| AI | one sentence becomes a finished slide on the tablet |
| master reserve | a reserved slot plays and the operator's delete gets 404 |
| master block | a blocked slide disappears from the tablet and returns when approved |
| fleet | the master sees the tablet online and what it plays |
| offline | with the server stopped both slides keep cycling, queued events arrive once after it returns |
| deactivate | the tablet shows "switched off", then recovers |
| games | a touch opens the menu, a move gets a reply, idle returns to the slides, the play is counted, a game the master disables leaves the menu |
| payment | a priced game shows a QR code, the pay page marks it paid, the game opens and closes itself when the pass ends, revenue is counted |
| video | an uploaded MP4 is downloaded and plays on the tablet |
| boot | after a reboot the app takes the screen with no launch command |
| update | the tablet installs the next version from the server by itself |
| tamper | a release with a wrong checksum is refused |

## Limits

- **A real payment provider.** The pay page is a stand-in for a hosted checkout, so paying here is a button on a test page. A deployment would put Stripe Checkout behind the same purchase record and let its webhook mark the purchase paid; [api-analytics-hub](https://github.com/Exalt24/api-analytics-hub) has that provider interface, signed webhooks and refunds against Stripe's own mock server. A pass lives in the tablet's memory, so a restart ends it.
- **Subscriptions, promotional codes and revenue sharing.** Not in this repository.
- **Two games.** Tic-tac-toe and a memory match. Trivia, word puzzles, solitaire and multiplayer are not built.
- **A real tablet.** It has been run on an emulator set to a 7 inch screen, not on tablet hardware. Boot behaviour and the update prompt differ between vendors.
- **Silent updates need the device owner.** A tablet that is not set up as one would show the system's install prompt instead.
- **SQLite, one process.** Enough for this demonstration. The same schema fits Postgres, and the sync endpoints are written to be cheap (ETag, one heartbeat per interval).
- **Sign-in is a bearer token per operator**, returned once when the master creates the operator. A product would add proper accounts and password reset. The dashboard has no form for creating operators; that is an API call.
- **Media is stored in the database.** Pictures up to 2 MB and MP4 files up to 20 MB are kept as rows; a larger fleet would move them to object storage. A video is played as uploaded, with no transcoding.

## Stack

Java (Android, no Gradle), Python, FastAPI, SQLite, Pillow, segno, pytest, a language model through the Groq API.

## License

MIT, see [`LICENSE`](LICENSE).
