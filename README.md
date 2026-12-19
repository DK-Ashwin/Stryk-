# Stryk! — Live Cricket Scoring & Umpire Device Handoff

**Stryk!** is a zero-dependency web app for scoring live cricket matches where **only authorized umpires can edit the score**, spectators get a **real-time read-only scoreboard**, and umpires can seamlessly **hand off scoring to another device** (for example, when their phone battery runs low) via a **special continuation link**, **QR code**, or **Match Code + Umpire PIN**.

## Features

- **Complete Cricket Scoring Engine (Event-Sourced)**
  - Runs (`0`, `1`, `2`, `3`, `4`, `6`, custom `5+`), Wides, No Balls (with **Free Hit** enforcement), Byes, Leg Byes.
  - Wickets: Bowled, Caught, LBW, Run Out (with strike-crossing option), Stumped, Hit Wicket, Retired Out.
  - Automatic strike rotation on odd runs and end of over, maiden over detection, consecutive-over bowler guard, Fall of Wickets, Partnerships, CRR/RRR, Projected Score, and Match Result banner.
  - Full **Scorecard**, **Overs**, and **Ball-by-Ball Commentary** tabs.
  - Exact **Undo Last** at any moment (replays the SQLite event stream deterministically).
- **Umpire-Only Edit Lock**
  - Every spectator link (`/match/<id>`) is strictly **read-only** — enforced on the backend API (`401`/`403` without an active umpire session token).
  - Live updates stream to spectators and co-umpire devices via Server-Sent Events (SSE).
  - PBKDF2-SHA256 hashed Umpire PINs and SHA-256 hashed session & handoff tokens stored in SQLite (`WAL` mode).
- **Battery-Safe Device Handoff (Special Continuation Link)**
  - **One-Time Takeover mode** (default): Claiming the link on Device B atomically grants control to Device B, marks the link as used, and **immediately revokes Device A** so two phones cannot accidentally double-score.
  - **Co-Umpire Shared mode**: Allows multiple authorized umpires/scorers to stay active simultaneously with optimistic concurrency (`409 Conflict` version guard).
  - **Built-in pure-Python QR Code** for instant phone-to-phone scanning on the field (works even on offline local Wi-Fi!).
  - **Link-preview safe**: Opening `/handoff/<token>` strips the secret token from the browser URL bar immediately and shows a preview before requiring a click (`POST /api/handoff/claim`), so WhatsApp/Telegram/iMessage link preview bots never burn a one-time link.
  - **Expiry & Revocation**: Choose 15m, 1h, 6h, 24h, or never; inspect and revoke active devices or links at any time.
  - **Low-battery nudge**: On browsers supporting the Battery Status API, umpires see a quick **Hand Off Now** pill when battery drops to 25% or below.
  - **Dead-phone recovery**: If Device A shuts down before sharing a link, open Stryk! on Device B and tap **Resume with Code** using the **Match Code** (e.g. `STRYK-4829`) + **Umpire PIN**.
- **Zero Dependencies**
  - Runs directly with Python 3.10+ standard library and SQLite. Works offline or on local Wi-Fi with no external CDNs required.

## Quick Start

```bash
python3 server.py --port 8080
```

Then open:
- Local browser: `http://127.0.0.1:8080`
- Other phones on the same Wi-Fi: use the `Network: http://<your-lan-ip>:8080` URL printed in the terminal.

Optional flags / environment variables:
- `--host` / `STRYK_HOST` (default `0.0.0.0`)
- `--port` / `PORT` / `STRYK_PORT` (default `8080`)
- `--db` / `STRYK_DB` (default `./stryk.db`)

## Running Tests

```bash
python3 -m unittest discover -s tests -v
```

