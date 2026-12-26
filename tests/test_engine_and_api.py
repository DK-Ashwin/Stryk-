"""Automated tests for Stryk! cricket engine, QR generator, API auth, and device handoff."""

from __future__ import annotations

import json
import sys
import tempfile
import threading
import unittest
from http.cookiejar import CookieJar
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import HTTPCookieProcessor, Request, build_opener

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from engine import replay_match, validate_event
from ocr_players import parse_player_names, tesseract_available
from pdf_report import build_match_pdf, build_scorecard_filename
from qr import make_qr_matrix, qr_svg
from server import create_app_server


def _meta(overs: int = 2, players_per_side: int = 4) -> dict:
    return {
        "id": "m_test01",
        "match_code": "STRYK-1001",
        "title": "Test Match",
        "venue": "Oval",
        "team_a": "Alpha",
        "team_b": "Beta",
        "overs": overs,
        "players_per_side": players_per_side,
        "toss_winner": "Alpha",
        "toss_decision": "bat",
        "squad_a": ["A1", "A2", "A3", "A4"],
        "squad_b": ["B1", "B2", "B3", "B4"],
        "created_at": "2026-12-19T00:00:00+00:00",
        "updated_at": "2026-12-19T00:00:00+00:00",
    }


def _apply(events: list[dict], etype: str, payload: dict, meta: dict | None = None) -> dict:
    m = meta or _meta()
    st = replay_match(m, events)
    err = validate_event(st, etype, payload)
    if err:
        raise ValueError(err)
    events.append({"seq": len(events) + 1, "event_type": etype, "payload": payload})
    return replay_match(m, events)


class EngineTests(unittest.TestCase):
    def test_strike_rotation_and_over_completion_with_maiden(self):
        m = _meta(overs=2, players_per_side=11)
        events = [{"seq": 1, "event_type": "start_innings", "payload": {"striker": "A1", "non_striker": "A2", "bowler": "B1"}}]
        st = replay_match(m, events)
        # 6 dots -> maiden over, end of over rotates strike A1 <-> A2
        for _ in range(6):
            st = _apply(events, "ball", {"bat_runs": 0}, m)
        inn = st["innings"][0]
        self.assertEqual(inn["overs_display"], "1.0")
        self.assertEqual(inn["striker"], "A2")
        self.assertEqual(inn["non_striker"], "A1")
        self.assertTrue(inn["needs_new_bowler"])
        self.assertEqual(inn["bowlers"]["B1"]["maidens"], 1)
        # Same bowler cannot bowl consecutive overs
        with self.assertRaises(ValueError):
            _apply(events, "set_bowler", {"bowler": "B1"}, m)
        st = _apply(events, "set_bowler", {"bowler": "B2"}, m)
        # Single rotates strike back to A1
        st = _apply(events, "ball", {"bat_runs": 1}, m)
        self.assertEqual(st["innings"][0]["striker"], "A1")
        self.assertEqual(st["innings"][0]["runs"], 1)

    def test_wide_noball_free_hit_and_byes(self):
        m = _meta(overs=2, players_per_side=11)
        events = [{"seq": 1, "event_type": "start_innings", "payload": {"striker": "A1", "non_striker": "A2", "bowler": "B1"}}]
        # Wide does not advance legal balls
        st = _apply(events, "ball", {"extra_type": "wide", "extra_runs": 1}, m)
        inn = st["innings"][0]
        self.assertEqual(inn["runs"], 2)
        self.assertEqual(inn["legal_balls"], 0)
        self.assertEqual(inn["striker"], "A2")  # 1 running run swaps strike
        # No ball + 4 off bat sets free hit
        st = _apply(events, "ball", {"extra_type": "no_ball", "bat_runs": 4}, m)
        inn = st["innings"][0]
        self.assertEqual(inn["runs"], 7)
        self.assertEqual(inn["legal_balls"], 0)
        self.assertTrue(inn["free_hit"])
        self.assertEqual(inn["batters"]["A2"]["fours"], 1)
        # Wide persists free hit
        st = _apply(events, "ball", {"extra_type": "wide"}, m)
        self.assertTrue(st["innings"][0]["free_hit"])
        # Bowled is disallowed on Free Hit
        with self.assertRaises(ValueError):
            _apply(events, "ball", {"is_wicket": True, "wicket_kind": "bowled"}, m)
        # Run out IS allowed on Free Hit
        st = _apply(events, "ball", {"is_wicket": True, "wicket_kind": "run_out", "out_batter": "A2", "fielder": "B2", "next_batter": "A3"}, m)
        inn = st["innings"][0]
        self.assertFalse(inn["free_hit"])
        self.assertEqual(inn["wickets"], 1)
        self.assertEqual(inn["bowlers"]["B1"]["wickets"], 0)  # Run out not credited to bowler
        self.assertEqual(inn["legal_balls"], 1)
        # Leg bye not charged to bowler
        before_bw_runs = inn["bowlers"]["B1"]["runs"]
        st = _apply(events, "ball", {"extra_type": "leg_bye", "extra_runs": 2}, m)
        self.assertEqual(st["innings"][0]["bowlers"]["B1"]["runs"], before_bw_runs)
        self.assertEqual(st["innings"][0]["extras"]["leg_byes"], 2)

    def test_full_match_chase_and_result(self):
        m = _meta(overs=1, players_per_side=3)
        events = [{"seq": 1, "event_type": "start_innings", "payload": {"striker": "A1", "non_striker": "A2", "bowler": "B1"}}]
        st = _apply(events, "ball", {"bat_runs": 6}, m)
        st = _apply(events, "ball", {"bat_runs": 4}, m)
        # End innings after 2 wickets (players_per_side=3 -> max_wickets=2)
        st = _apply(events, "ball", {"is_wicket": True, "wicket_kind": "bowled", "next_batter": "A3"}, m)
        st = _apply(events, "ball", {"is_wicket": True, "wicket_kind": "caught", "fielder": "B2"}, m)
        self.assertEqual(st["status"], "innings_break")
        self.assertEqual(st["innings"][0]["runs"], 10)
        # Start 2nd innings chase of 11
        st = _apply(events, "start_innings", {"striker": "B1", "non_striker": "B2", "bowler": "A1"}, m)
        st = _apply(events, "ball", {"bat_runs": 6}, m)
        st = _apply(events, "ball", {"bat_runs": 6}, m)
        self.assertEqual(st["status"], "completed")
        self.assertEqual(st["result"]["winner"], "Beta")
        self.assertIn("Beta won by 2 wickets", st["result"]["summary"])

    def test_custom_runs_reason_and_penalty_extras(self):
        m = _meta(overs=2, players_per_side=11)
        events = [{"seq": 1, "event_type": "start_innings", "payload": {"striker": "A1", "non_striker": "A2", "bowler": "B1"}}]
        # 5 bat runs with Overthrow reason -> legal ball, credited to striker & bowler
        st = _apply(events, "ball", {"bat_runs": 5, "run_reason": "Overthrow — 1 + 4 boundary"}, m)
        inn = st["innings"][0]
        self.assertEqual(inn["runs"], 5)
        self.assertEqual(inn["legal_balls"], 1)
        self.assertEqual(inn["batters"]["A1"]["runs"], 5)
        self.assertEqual(inn["bowlers"]["B1"]["runs"], 5)
        self.assertEqual(inn["recent_balls"][-1]["run_reason"], "Overthrow — 1 + 4 boundary")
        self.assertIn("Overthrow", inn["commentary"][0]["text"])
        # 5 penalty runs (helmet) -> credited to extras.penalty, NOT batter/bowler, NOT legal ball
        st = _apply(events, "ball", {"extra_type": "penalty", "bat_runs": 0, "extra_runs": 5, "run_reason": "Penalty runs (helmet / equipment)"}, m)
        inn = st["innings"][0]
        self.assertEqual(inn["runs"], 10)
        self.assertEqual(inn["legal_balls"], 1)
        self.assertEqual(inn["extras"]["penalty"], 5)
        self.assertEqual(inn["extras"]["total"], 5)
        self.assertEqual(inn["bowlers"]["B1"]["runs"], 5)
        self.assertEqual(inn["recent_balls"][-1]["label"], "5P")
        self.assertIn("helmet", inn["commentary"][0]["text"])


class QRTests(unittest.TestCase):
    def test_qr_svg_and_finder_patterns(self):
        url = "http://192.168.1.42:8080/handoff/abcDEF1234567890xyz_token"
        mat = make_qr_matrix(url)
        n = len(mat)
        self.assertGreaterEqual(n, 21)
        self.assertEqual((n - 17) % 4, 0)
        # Top-left finder corners dark
        for r in range(7):
            self.assertEqual(mat[r][0], 1)
            self.assertEqual(mat[r][6], 1)
        svg = qr_svg(url)
        self.assertIn("<svg", svg)
        self.assertIn("</svg>", svg)
        self.assertIn("<path d=\"", svg)

    def test_qr_long_url_v7_plus(self):
        url = "https://stryk-cricket.example.com/handoff/" + ("A" * 120)
        mat = make_qr_matrix(url)
        self.assertGreaterEqual(len(mat), 45)  # Version >= 7


class APIClient:
    def __init__(self, base_url: str) -> None:
        self.base_url = base_url
        self.cj = CookieJar()
        self.opener = build_opener(HTTPCookieProcessor(self.cj))

    def request(self, method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = Request(
            self.base_url + path,
            data=data,
            method=method,
            headers={"Content-Type": "application/json"},
        )
        try:
            with self.opener.open(req, timeout=5) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except HTTPError as err:
            return err.code, json.loads(err.read().decode("utf-8"))


class ServerIntegrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "test.db"
        self.server = create_app_server(host="127.0.0.1", port=0, db_path=self.db_path)
        self.port = self.server.server_port
        self.base_url = f"http://127.0.0.1:{self.port}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def _signed_in_client(self, username: str = "umpire1", password: str = "secret123") -> APIClient:
        c = APIClient(self.base_url)
        code, _ = c.request("POST", "/api/auth/signup", {"username": username, "password": password, "display_name": username.title()})
        self.assertEqual(code, 201)
        return c

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def test_umpire_auth_and_device_handoff_lifecycle(self):
        dev_a = self._signed_in_client("dev_a_user")
        dev_b = APIClient(self.base_url)
        dev_c = APIClient(self.base_url)
        spectator = APIClient(self.base_url)

        # Device A creates match
        code, data = dev_a.request(
            "POST",
            "/api/matches",
            {
                "team_a": "Lions",
                "team_b": "Tigers",
                "overs": 5,
                "players_per_side": 11,
                "umpire_pin": "2468",
                "striker": "Sam",
                "non_striker": "Max",
                "bowler": "Jay",
            },
        )
        self.assertEqual(code, 201)
        self.assertTrue(data["is_umpire"])
        mid = data["match"]["id"]
        match_code = data["match"]["match_code"]

        # Spectator can read match, cannot edit
        code, sdata = spectator.request("GET", f"/api/matches/{mid}")
        self.assertEqual(code, 200)
        self.assertFalse(sdata["is_umpire"])
        code, _ = spectator.request("POST", f"/api/matches/{mid}/events", {"event_type": "ball", "payload": {"bat_runs": 4}})
        self.assertEqual(code, 401)
        code, _ = spectator.request("POST", f"/api/matches/{mid}/undo", {})
        self.assertEqual(code, 401)
        code, _ = spectator.request("POST", f"/api/matches/{mid}/handoff", {"mode": "takeover"})
        self.assertEqual(code, 401)
        code, _ = spectator.request("DELETE", f"/api/matches/{mid}")
        self.assertEqual(code, 401)

        # Device A records two balls
        code, data = dev_a.request("POST", f"/api/matches/{mid}/events", {"event_type": "ball", "payload": {"bat_runs": 4}, "expected_version": 1})
        self.assertEqual(code, 200)
        self.assertEqual(data["match"]["innings"][0]["runs"], 4)
        code, data = dev_a.request("POST", f"/api/matches/{mid}/events", {"event_type": "ball", "payload": {"bat_runs": 1}, "expected_version": 2})
        self.assertEqual(code, 200)
        self.assertEqual(data["match"]["version"], 3)

        # Device A creates ONE-TIME TAKEOVER handoff link (battery dying!)
        code, ho = dev_a.request("POST", f"/api/matches/{mid}/handoff", {"mode": "takeover", "expires_minutes": 30, "label": "Backup phone"})
        self.assertEqual(code, 201)
        self.assertIn("<svg", ho["qr_svg"])
        token = ho["url"].rsplit("/", 1)[-1]

        # Link-preview bot calls preview twice — must NOT consume token!
        code, prev1 = dev_b.request("GET", f"/api/handoff/preview?token={token}")
        self.assertEqual(code, 200)
        self.assertTrue(prev1["valid"])
        self.assertEqual(prev1["mode"], "takeover")
        code, prev2 = dev_b.request("GET", f"/api/handoff/preview?token={token}")
        self.assertTrue(prev2["valid"])

        # Device B claims takeover link
        code, claimed = dev_b.request("POST", "/api/handoff/claim", {"token": token, "device_label": "Umpire iPhone 2"})
        self.assertEqual(code, 200)
        self.assertTrue(claimed["is_umpire"])
        self.assertTrue(claimed["revoked_others"])
        self.assertEqual(claimed["match"]["innings"][0]["runs"], 5)

        # Token is now burned (cannot be reused!)
        code, reuse = dev_c.request("POST", "/api/handoff/claim", {"token": token})
        self.assertEqual(code, 400)

        # Device A is now LOCKED OUT (CONTROL_TRANSFERRED)
        code, blocked = dev_a.request("POST", f"/api/matches/{mid}/events", {"event_type": "ball", "payload": {"bat_runs": 6}})
        self.assertEqual(code, 403)
        self.assertEqual(blocked["code"], "CONTROL_TRANSFERRED")

        # Device B continues seamlessly from exact state
        code, data = dev_b.request("POST", f"/api/matches/{mid}/events", {"event_type": "ball", "payload": {"bat_runs": 6}, "expected_version": 3})
        self.assertEqual(code, 200)
        self.assertEqual(data["match"]["innings"][0]["runs"], 11)
        self.assertEqual(data["match"]["innings"][0]["overs_display"], "0.3")

        # Shared co-umpire link allows B and C to stay active together
        code, sho = dev_b.request("POST", f"/api/matches/{mid}/handoff", {"mode": "shared", "expires_minutes": 60})
        self.assertEqual(code, 201)
        stoken = sho["url"].rsplit("/", 1)[-1]
        code, sc = dev_c.request("POST", "/api/handoff/claim", {"token": stoken, "device_label": "Co-umpire"})
        self.assertEqual(code, 200)
        self.assertFalse(sc["revoked_others"])

        # Stale version conflict protection
        code, conf = dev_b.request("POST", f"/api/matches/{mid}/events", {"event_type": "ball", "payload": {"bat_runs": 1}, "expected_version": 2})
        self.assertEqual(code, 409)
        self.assertEqual(conf["code"], "VERSION_CONFLICT")

        # Both B and C can score with correct version
        code, _ = dev_c.request("POST", f"/api/matches/{mid}/events", {"event_type": "ball", "payload": {"bat_runs": 2}, "expected_version": 4})
        self.assertEqual(code, 200)
        code, _ = dev_b.request("POST", f"/api/matches/{mid}/undo", {"expected_version": 5})
        self.assertEqual(code, 200)

        # PIN recovery login rejects wrong PIN and accepts valid PIN with takeover
        code, _ = dev_a.request("POST", "/api/auth/pin-login", {"match_code": match_code, "pin": "0000"})
        self.assertEqual(code, 401)
        code, rec = dev_a.request("POST", "/api/auth/pin-login", {"match_code": match_code, "pin": "2468", "takeover": True})
        self.assertEqual(code, 200)
        self.assertTrue(rec["is_umpire"])

        # B and C are now locked out after A reclaimed with takeover
        code, _ = dev_b.request("POST", f"/api/matches/{mid}/events", {"event_type": "ball", "payload": {"bat_runs": 1}})
        self.assertEqual(code, 403)
        code, _ = dev_c.request("POST", f"/api/matches/{mid}/events", {"event_type": "ball", "payload": {"bat_runs": 1}})
        self.assertEqual(code, 403)

    def test_demo_match_and_pin_rotation(self):
        client = self._signed_in_client("demo_owner")
        code, demo = client.request("POST", "/api/matches/demo", {})
        self.assertEqual(code, 201)
        mid = demo["match"]["id"]
        self.assertEqual(demo["demo_pin"], "1234")
        self.assertGreater(demo["match"]["innings"][0]["runs"], 0)
        # Rotate PIN
        code, _ = client.request("POST", f"/api/matches/{mid}/pin", {"pin": "9876"})
        self.assertEqual(code, 200)
        other = APIClient(self.base_url)
        code, _ = other.request("POST", "/api/auth/pin-login", {"match_code": demo["match"]["match_code"], "pin": "1234"})
        self.assertEqual(code, 401)
        code, _ = other.request("POST", "/api/auth/pin-login", {"match_code": demo["match"]["match_code"], "pin": "9876"})
        self.assertEqual(code, 200)

    def test_scorecard_pdf_endpoint_and_multipage(self):
        # Unit test: full completed match with special chars & multiple overs
        m = _meta(overs=12, players_per_side=11)
        m["title"] = "Royal XI vs Tigers — Final (Day/Night)"
        m["venue"] = "St. John's Ground \\ West"
        m["squad_a"] = [f"Alpha Player {i}" for i in range(1, 12)]
        m["squad_b"] = [f"Beta Bowler {i}" for i in range(1, 12)]
        events = [{"seq": 1, "event_type": "start_innings", "payload": {"striker": "Alpha Player 1", "non_striker": "Alpha Player 2", "bowler": "Beta Bowler 1"}}]
        st = replay_match(m, events)
        for ov in range(12):
            bowler = f"Beta Bowler {(ov % 4) + 1}"
            if ov > 0:
                st = _apply(events, "set_bowler", {"bowler": bowler}, m)
            for b in range(6):
                runs = [0, 1, 4, 6, 2, 0][b]
                st = _apply(events, "ball", {"bat_runs": runs}, m)
        st = _apply(events, "start_innings", {"striker": "Beta Bowler 1", "non_striker": "Beta Bowler 2", "bowler": "Alpha Player 1"}, m)
        for ov in range(12):
            bowler = f"Alpha Player {(ov % 4) + 1}"
            if ov > 0:
                st = _apply(events, "set_bowler", {"bowler": bowler}, m)
            for b in range(6):
                st = _apply(events, "ball", {"bat_runs": 1 if b % 2 == 0 else 0}, m)
        st["notes"].append({"seq": 999, "text": "Player of the Match: Alpha Player 1 (75+ runs) — crisp timing."})
        pdf_bytes = build_match_pdf(st)
        self.assertTrue(pdf_bytes.startswith(b"%PDF-1.4\n"))
        self.assertTrue(pdf_bytes.rstrip().endswith(b"%%EOF"))
        self.assertIn(b"/Type /Pages /Kids [", pdf_bytes)
        self.assertIn(b"Alpha Player 1", pdf_bytes)
        self.assertIn(b"Beta Bowler 1", pdf_bytes)
        self.assertIn(b"won by", pdf_bytes)
        # Long 24-over match should paginate cleanly across >= 2 pages
        self.assertIn(b"Page 2 of", pdf_bytes)
        fname = build_scorecard_filename(st)
        self.assertTrue(fname.endswith(".pdf"))

        # API test: spectator (no auth cookie) and umpire can download PDF
        umpire = self._signed_in_client("pdf_owner")
        code, demo = umpire.request("POST", "/api/matches/demo", {})
        self.assertEqual(code, 201)
        mid = demo["match"]["id"]

        spectator = APIClient(self.base_url)
        req = Request(f"{self.base_url}/api/matches/{mid}/scorecard.pdf", method="GET")
        with spectator.opener.open(req) as resp:
            body = resp.read()
            self.assertEqual(resp.status, 200)
            self.assertEqual(resp.headers.get("Content-Type"), "application/pdf")
            cd = resp.headers.get("Content-Disposition") or ""
            self.assertIn("attachment;", cd)
            self.assertIn(".pdf", cd)
            self.assertTrue(body.startswith(b"%PDF-1.4"))

        # Inline preview parameter works too
        req_inline = Request(f"{self.base_url}/api/matches/{mid}/scorecard.pdf?inline=1", method="GET")
        with spectator.opener.open(req_inline) as resp:
            self.assertIn("inline;", resp.headers.get("Content-Disposition") or "")

        # Non-existent match returns 404
        with self.assertRaises(HTTPError) as ctx:
            spectator.opener.open(Request(f"{self.base_url}/api/matches/nonexistent99/scorecard.pdf", method="GET"))
        self.assertEqual(ctx.exception.code, 404)

    def test_playing_xi_squad_limit_enforced(self):
        client = self._signed_in_client("xi_owner")
        twelve = [f"P{i}" for i in range(1, 13)]
        eleven = [f"P{i}" for i in range(1, 12)]

        # 12 unique players with players_per_side=11 is rejected
        code, err = client.request(
            "POST",
            "/api/matches",
            {
                "team_a": "Alpha",
                "team_b": "Beta",
                "overs": 5,
                "players_per_side": 11,
                "umpire_pin": "2468",
                "squad_a": twelve,
                "squad_b": eleven,
            },
        )
        self.assertEqual(code, 400)
        self.assertIn("11 players", err["error"])

        # 11 unique players (plus a case-insensitive duplicate) succeeds and deduplicates
        code, created = client.request(
            "POST",
            "/api/matches",
            {
                "team_a": "Alpha",
                "team_b": "Beta",
                "overs": 5,
                "players_per_side": 11,
                "umpire_pin": "2468",
                "squad_a": eleven + ["p1"],
                "squad_b": eleven,
            },
        )
        self.assertEqual(code, 201)
        self.assertEqual(len(created["match"]["squad_a"]), 11)
        mid = created["match"]["id"]

        # Adding a 12th unique player via add_player event is rejected
        code, err = client.request(
            "POST",
            f"/api/matches/{mid}/events",
            {"event_type": "add_player", "payload": {"team": "A", "name": "P12"}},
        )
        self.assertEqual(code, 400)
        self.assertIn("11 players", err["error"])

    def test_impact_sub_lifecycle_rules_undo_and_pdf(self):
        client = self._signed_in_client("imp_owner")
        xi_a = [f"A{i}" for i in range(1, 12)]
        xi_b = [f"B{i}" for i in range(1, 12)]
        subs_a = ["ASub1", "ASub2", "ASub3", "ASub4"]

        # Reject 5th impact sub (exceeds 15-member squad for 11-a-side)
        code, err = client.request(
            "POST",
            "/api/matches",
            {
                "team_a": "Alpha",
                "team_b": "Beta",
                "overs": 4,
                "players_per_side": 11,
                "umpire_pin": "2468",
                "squad_a": xi_a,
                "squad_b": xi_b,
                "impact_subs_a": subs_a + ["ASub5"],
            },
        )
        self.assertEqual(code, 400)
        self.assertIn("4 Impact Subs", err["error"])

        # Create valid 15-member squad (11 XI + 4 Impact Subs)
        code, created = client.request(
            "POST",
            "/api/matches",
            {
                "team_a": "Alpha",
                "team_b": "Beta",
                "overs": 4,
                "players_per_side": 11,
                "umpire_pin": "2468",
                "squad_a": xi_a,
                "squad_b": xi_b,
                "impact_subs_a": subs_a,
                "impact_subs_b": ["BSub1"],
                "striker": "A1",
                "non_striker": "A2",
                "bowler": "B1",
            },
        )
        self.assertEqual(code, 201)
        mid = created["match"]["id"]
        self.assertEqual(len(created["match"]["impact_subs_a"]), 4)
        self.assertEqual(created["match"]["innings"][0]["max_wickets"], 10)

        # Cannot replace A1 while currently at the crease
        code, err = client.request(
            "POST",
            f"/api/matches/{mid}/events",
            {"event_type": "impact_sub", "payload": {"team": "A", "player_in": "ASub1", "player_out": "A1"}},
        )
        self.assertEqual(code, 400)
        self.assertIn("at the crease", err["error"])

        # Bowl 1 legal ball -> cannot replace bowler B1 mid-over
        code, _ = client.request(
            "POST",
            f"/api/matches/{mid}/events",
            {"event_type": "ball", "payload": {"bat_runs": 1}},
        )
        self.assertEqual(code, 200)
        code, err = client.request(
            "POST",
            f"/api/matches/{mid}/events",
            {"event_type": "impact_sub", "payload": {"team": "B", "player_in": "BSub1", "player_out": "B1"}},
        )
        self.assertEqual(code, 400)
        self.assertIn("mid-over", err["error"])

        # Dismiss A1 (now not at crease) and bring in A3
        code, _ = client.request(
            "POST",
            f"/api/matches/{mid}/events",
            {"event_type": "ball", "payload": {"is_wicket": True, "wicket_kind": "bowled", "out_batter": "A2", "next_batter": "A3"}},
        )
        self.assertEqual(code, 200)

        # Valid Impact Sub: ASub1 replaces dismissed A2 (max_wickets stays 10)
        code, sub_res = client.request(
            "POST",
            f"/api/matches/{mid}/events",
            {"event_type": "impact_sub", "payload": {"team": "A", "player_in": "ASub1", "player_out": "A2"}},
        )
        self.assertEqual(code, 200)
        m = sub_res["match"]
        self.assertIn("ASub1", m["squad_a"])
        self.assertNotIn("A2", m["squad_a"])
        self.assertNotIn("ASub1", m["impact_subs_a"])
        self.assertEqual(m["impact_used"]["A"]["player_in"], "ASub1")
        self.assertEqual(m["impact_used"]["A"]["player_out"], "A2")
        self.assertEqual(m["innings"][0]["max_wickets"], 10)
        a2_row = next(b for b in m["innings"][0]["batters_list"] if b["name"] == "A2")
        self.assertTrue(a2_row["is_impact_out"])

        # Team A cannot use a second Impact Sub
        code, err = client.request(
            "POST",
            f"/api/matches/{mid}/events",
            {"event_type": "impact_sub", "payload": {"team": "A", "player_in": "ASub2", "player_out": "A11"}},
        )
        self.assertEqual(code, 400)
        self.assertIn("already used", err["error"])

        # PDF contains Impact Sub summary and [IMP OUT] tag
        pdf = build_match_pdf(m)
        self.assertIn(b"IMPACT SUBS", pdf)
        self.assertIn(b"ASub1 IN for A2", pdf)
        self.assertIn(b"IMP OUT", pdf)

        # Undo restores ASub1 back to bench and frees Impact Sub slot
        code, undone = client.request("POST", f"/api/matches/{mid}/undo", {})
        self.assertEqual(code, 200)
        self.assertIsNone(undone["match"]["impact_used"]["A"])
        self.assertIn("ASub1", undone["match"]["impact_subs_a"])
        self.assertIn("A2", undone["match"]["squad_a"])

    def test_match_awards_calculation_and_pdf(self):
        m = _meta(overs=2, players_per_side=5)
        events = [{"seq": 1, "event_type": "start_innings", "payload": {"striker": "A1", "non_striker": "A2", "bowler": "B1"}}]
        st = replay_match(m, events)
        # Over 1: A1 dominates with sixes & fours
        for r in [6, 6, 4, 4, 4, 1]:
            st = _apply(events, "ball", {"bat_runs": r}, m)
        st = _apply(events, "set_bowler", {"bowler": "B2"}, m)
        # Over 2: B2 bowls 4 dots and takes 2 wickets
        st = _apply(events, "ball", {"bat_runs": 0}, m)
        st = _apply(events, "ball", {"bat_runs": 0}, m)
        st = _apply(events, "ball", {"is_wicket": True, "wicket_kind": "bowled", "out_batter": "A1", "next_batter": "A3"}, m)
        st = _apply(events, "ball", {"bat_runs": 0}, m)
        st = _apply(events, "ball", {"bat_runs": 0}, m)
        st = _apply(events, "ball", {"is_wicket": True, "wicket_kind": "lbw", "out_batter": "A3", "next_batter": "A4"}, m)
        # Innings 2: B1 chases calmly with fours/dots
        st = _apply(events, "start_innings", {"striker": "B1", "non_striker": "B2", "bowler": "A1"}, m)
        for r in [4, 0, 2, 0, 1, 0]:
            st = _apply(events, "ball", {"bat_runs": r}, m)
        st = _apply(events, "set_bowler", {"bowler": "A2"}, m)
        for r in [0, 0, 0, 0, 0, 0]:
            st = _apply(events, "ball", {"bat_runs": r}, m)

        self.assertEqual(st["status"], "completed")
        awards = st["awards"]["by_key"]
        self.assertEqual(len(st["awards"]["list"]), 7)
        self.assertEqual(awards["motm"]["name"], "B2")  # double-wicket maiden (2/0)
        self.assertEqual(awards["game_changer"]["name"], "A1")
        self.assertNotEqual(awards["game_changer"]["name"], awards["motm"]["name"])
        self.assertEqual(awards["best_batter"]["name"], "A1")
        self.assertEqual(awards["best_bowler"]["name"], "B2")
        self.assertEqual(awards["most_dots"]["name"], "A2")  # 6 dot balls in maiden over
        self.assertEqual(awards["most_sixes"]["name"], "A1")
        self.assertEqual(awards["most_fours"]["name"], "A1")

        pdf = build_match_pdf(st)
        for heading in [b"MATCH AWARDS", b"MAN OF THE MATCH", b"GAME CHANGER", b"BEST BATTER", b"BEST BOWLER", b"MOST DOT BALLS", b"MOST SIXES", b"MOST FOURS"]:
            self.assertIn(heading, pdf)

    def test_account_scoped_match_history_and_isolation(self):
        # Unauthenticated visitors cannot create matches or see anyone's match history
        anon = APIClient(self.base_url)
        code, err = anon.request("POST", "/api/matches/demo", {})
        self.assertEqual(code, 401)
        self.assertEqual(err.get("code"), "AUTH_REQUIRED")
        code, lst = anon.request("GET", "/api/matches")
        self.assertEqual(code, 200)
        self.assertEqual(lst["matches"], [])
        self.assertIsNone(lst["user"])

        # Account A signs up and creates a match
        alice_dev1 = self._signed_in_client("alice_ump", "alicepass")
        code, created = alice_dev1.request("POST", "/api/matches/demo", {})
        self.assertEqual(code, 201)
        mid = created["match"]["id"]

        # Account A sees their match
        code, alist = alice_dev1.request("GET", "/api/matches")
        self.assertEqual(len(alist["matches"]), 1)
        self.assertEqual(alist["matches"][0]["id"], mid)

        # Unauthenticated visitor STILL sees empty history
        code, lst2 = anon.request("GET", "/api/matches")
        self.assertEqual(lst2["matches"], [])

        # Account B signs up and sees EMPTY history (isolated from Alice!)
        bob = self._signed_in_client("bob_ump", "bobpass1")
        code, blist = bob.request("GET", "/api/matches")
        self.assertEqual(blist["matches"], [])

        # Bob cannot delete Alice's match
        code, _ = bob.request("DELETE", f"/api/matches/{mid}")
        self.assertEqual(code, 403)

        # Alice logs in on a DIFFERENT device and sees her exact match history
        alice_dev2 = APIClient(self.base_url)
        code, _ = alice_dev2.request("POST", "/api/auth/login", {"username": "ALICE_UMP", "password": "wrong"})
        self.assertEqual(code, 401)
        code, _ = alice_dev2.request("POST", "/api/auth/login", {"username": "ALICE_UMP", "password": "alicepass"})
        self.assertEqual(code, 200)
        code, alist2 = alice_dev2.request("GET", "/api/matches")
        self.assertEqual(len(alist2["matches"]), 1)
        self.assertEqual(alist2["matches"][0]["id"], mid)

        # Direct spectator link STILL works without signing in
        code, spec = anon.request("GET", f"/api/matches/{mid}")
        self.assertEqual(code, 200)
        self.assertEqual(spec["match"]["id"], mid)

        # Alice signs out -> history immediately clears
        code, _ = alice_dev2.request("POST", "/api/auth/logout", {})
        self.assertEqual(code, 200)
        code, after_out = alice_dev2.request("GET", "/api/matches")
        self.assertEqual(after_out["matches"], [])

        # Alice deletes her match from Device 1
        code, _ = alice_dev1.request("DELETE", f"/api/matches/{mid}")
        self.assertEqual(code, 200)
        code, empty_after_del = alice_dev1.request("GET", "/api/matches")
        self.assertEqual(empty_after_del["matches"], [])

    def test_ocr_player_parser_and_endpoint(self):
        sample_text = """
        Team A Playing XI
        Date: 26 Dec 2026
        Venue: Central Oval
        1. Aarav Mehta (C)
        2) Rohan Iyer (WK)
        3 - Kabir Nair
        4. Dev Patel, Vikram Rao
        5. Aarav Mehta
        12th Man: Yash Tiwari
        Signature: ____
        """
        names = parse_player_names(sample_text)
        self.assertEqual(
            names,
            ["Aarav Mehta", "Rohan Iyer", "Kabir Nair", "Dev Patel", "Vikram Rao", "Yash Tiwari"],
        )

        # Auth required for /api/ocr/players
        anon = APIClient(self.base_url)
        code, err = anon.request("POST", "/api/ocr/players", {"image": ""})
        self.assertEqual(code, 401)
        self.assertEqual(err.get("code"), "AUTH_REQUIRED")

        # /api/info advertises ocr_available
        code, info = anon.request("GET", "/api/info")
        self.assertEqual(code, 200)
        self.assertIn("ocr_available", info)

        if tesseract_available():
            import base64
            import io
            from PIL import Image, ImageDraw, ImageFont

            img = Image.new("RGB", (900, 520), "white")
            draw = ImageDraw.Draw(img)
            try:
                font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 34)
            except Exception:
                font = ImageFont.load_default()
            lines = [
                "Playing XI",
                "1. Virat Sharma (C)",
                "2. Rohit Nair (WK)",
                "3. Shubman Verma",
                "4. Hardik Patel",
            ]
            y = 40
            for ln in lines:
                draw.text((50, y), ln, fill="black", font=font)
                y += 85
            buf = io.BytesIO()
            img.save(buf, format="PNG")
            data_url = "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")

            client = self._signed_in_client("ocr_tester", "pass1234")
            code, resp = client.request("POST", "/api/ocr/players", {"image": data_url})
            self.assertEqual(code, 200)
            self.assertTrue(resp["available"])
            self.assertEqual(resp["engine"], "tesseract")
            joined = " ".join(resp["players"])
            self.assertIn("Virat", joined)
            self.assertIn("Rohit", joined)
            self.assertIn("Shubman", joined)
            self.assertIn("Hardik", joined)

    def test_super_over_tie_and_second_super_over(self):
        m = _meta(overs=1, players_per_side=5)
        events = [{"seq": 1, "event_type": "start_innings", "payload": {"striker": "A1", "non_striker": "A2", "bowler": "B1"}}]
        st = replay_match(m, events)
        # Cannot start Super Over before match is tied
        with self.assertRaises(ValueError):
            _apply(events, "start_super_over", {"striker": "B1", "non_striker": "B2", "bowler": "A1"}, m)

        # Innings 1: Alpha scores 10
        for r in [2, 2, 2, 2, 1, 1]:
            st = _apply(events, "ball", {"bat_runs": r}, m)
        # Innings 2: Beta ties at 10
        st = _apply(events, "start_innings", {"striker": "B1", "non_striker": "B2", "bowler": "A1"}, m)
        for r in [4, 2, 1, 1, 1, 1]:
            st = _apply(events, "ball", {"bat_runs": r}, m)
        self.assertEqual(st["status"], "completed")
        self.assertEqual(st["result"]["type"], "tie")
        self.assertEqual(st["result"]["summary"], "Match Tied")

        # Start Super Over 1 (Beta bats first, 1 over, 2 wickets max)
        st = _apply(events, "start_super_over", {"striker": "B1", "non_striker": "B2", "bowler": "A1"}, m)
        so1 = st["innings"][-1]
        self.assertTrue(so1["is_super_over"])
        self.assertEqual(so1["batting_team"], "Beta")
        self.assertEqual(so1["max_overs"], 1)
        self.assertEqual(so1["max_wickets"], 2)
        self.assertEqual(so1["label"], "Super Over - Inn 1".replace("-", "—"))

        # Beta loses 2 wickets (all out in Super Over after 2 balls) with 6 runs
        st = _apply(events, "ball", {"bat_runs": 6}, m)
        st = _apply(events, "ball", {"is_wicket": True, "wicket_kind": "bowled", "out_batter": "B1", "next_batter": "B3"}, m)
        st = _apply(events, "ball", {"is_wicket": True, "wicket_kind": "lbw", "out_batter": "B3"}, m)
        self.assertEqual(st["status"], "innings_break")
        self.assertEqual(st["innings"][-1]["runs"], 6)
        self.assertEqual(st["innings"][-1]["end_reason"], "all_out")

        # Alpha ties Super Over 1 at 6
        st = _apply(events, "start_innings", {"striker": "A1", "non_striker": "A2", "bowler": "B1"}, m)
        self.assertEqual(st["innings"][-1]["target"], 7)
        for r in [1, 1, 1, 1, 1, 1]:
            st = _apply(events, "ball", {"bat_runs": r}, m)
        self.assertEqual(st["status"], "completed")
        self.assertEqual(st["result"]["type"], "tie")
        self.assertEqual(st["result"]["summary"], "Super Over Tied")

        # Start Super Over 2 (Alpha bats first now since Alpha batted second in SO1)
        st = _apply(events, "start_super_over", {"striker": "A1", "non_striker": "A2", "bowler": "B1"}, m)
        self.assertEqual(st["innings"][-1]["label"], "Super Over 2 — Inn 1")
        for r in [6, 0, 0, 0, 0, 0]:
            st = _apply(events, "ball", {"bat_runs": r}, m)
        # Beta chases down 7 in 2 balls -> wins Super Over 2!
        st = _apply(events, "start_innings", {"striker": "B1", "non_striker": "B2", "bowler": "A1"}, m)
        st = _apply(events, "ball", {"bat_runs": 4}, m)
        st = _apply(events, "ball", {"bat_runs": 4}, m)
        self.assertEqual(st["status"], "completed")
        self.assertEqual(st["result"]["winner"], "Beta")
        self.assertTrue(st["result"]["is_super_over"])
        self.assertIn("won the Super Over 2", st["result"]["summary"])

        # Main match awards ignore Super Over 6s (Alpha/Beta hit 0 sixes in main match!)
        self.assertFalse(st["awards"]["by_key"]["most_sixes"]["has_winner"])

        # PDF includes Super Over headings
        pdf = build_match_pdf(st)
        self.assertIn(b"Super Over", pdf)
        self.assertIn(b"Super Over 2", pdf)


if __name__ == "__main__":
    unittest.main()

