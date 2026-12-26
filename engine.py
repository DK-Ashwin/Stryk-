"""Pure event-sourced cricket scoring engine for Stryk!.

Every match state is computed deterministically by replaying its ordered list
of events. That guarantees exact undo, auditability, zero state drift, and
lossless handoff between umpire devices.
"""

from __future__ import annotations

from copy import deepcopy
from typing import Any

LEGAL_WICKET_KINDS = {
    "bowled",
    "caught",
    "lbw",
    "run_out",
    "stumped",
    "hit_wicket",
    "retired_out",
}

BOWLER_CREDITED_WICKETS = {"bowled", "caught", "lbw", "stumped", "hit_wicket"}


def format_overs(legal_balls: int) -> str:
    overs, balls = divmod(max(0, legal_balls), 6)
    return f"{overs}.{balls}"


def safe_rate(runs: int, legal_balls: int) -> float:
    if legal_balls <= 0:
        return 0.0
    return round((runs * 6) / legal_balls, 2)


def safe_strike_rate(runs: int, balls: int) -> float:
    if balls <= 0:
        return 0.0
    return round((runs * 100) / balls, 2)


def normalize_name(name: str, fallback: str = "") -> str:
    cleaned = " ".join((name or "").strip().split())
    return cleaned[:48] if cleaned else fallback


def _new_batter(name: str, order: int) -> dict[str, Any]:
    return {
        "name": name,
        "order": order,
        "runs": 0,
        "balls": 0,
        "fours": 0,
        "sixes": 0,
        "is_out": False,
        "retired_hurt": False,
        "dismissal": "not out",
        "did_bat": True,
    }


def _new_bowler(name: str) -> dict[str, Any]:
    return {
        "name": name,
        "legal_balls": 0,
        "maidens": 0,
        "runs": 0,
        "wickets": 0,
        "wides": 0,
        "no_balls": 0,
        "dots": 0,
    }


def _new_innings(
    number: int,
    batting_team: str,
    bowling_team: str,
    max_overs: int,
    max_wickets: int,
    target: int | None = None,
    is_super_over: bool = False,
    super_over_number: int | None = None,
) -> dict[str, Any]:
    if is_super_over:
        so_prefix = "Super Over" if (super_over_number or 1) == 1 else f"Super Over {super_over_number}"
        label = f"{so_prefix} — Inn {1 if target is None else 2}"
    else:
        label = f"Innings {number}"
    return {
        "number": number,
        "label": label,
        "is_super_over": is_super_over,
        "super_over_number": super_over_number,
        "batting_team": batting_team,
        "bowling_team": bowling_team,
        "max_overs": max_overs,
        "max_wickets": max_wickets,
        "target": target,
        "runs": 0,
        "wickets": 0,
        "legal_balls": 0,
        "extras": {"wides": 0, "no_balls": 0, "byes": 0, "leg_byes": 0, "penalty": 0, "total": 0},
        "striker": None,
        "non_striker": None,
        "current_bowler": None,
        "last_bowler": None,
        "free_hit": False,
        "needs_new_bowler": False,
        "needs_new_batter": False,
        "batters": {},
        "batter_order": [],
        "bowlers": {},
        "bowler_order": [],
        "fall_of_wickets": [],
        "partnership": {"runs": 0, "balls": 0, "batter1": None, "batter2": None},
        "overs_log": [],
        "recent_balls": [],
        "current_over_runs": 0,
        "current_over_had_extra": False,
        "current_over_legal_balls": 0,
        "status": "in_progress",
        "end_reason": None,
        "commentary": [],
    }


def _ensure_batter(inn: dict[str, Any], name: str) -> dict[str, Any]:
    key = name.strip()
    if key not in inn["batters"]:
        order = len(inn["batter_order"]) + 1
        inn["batters"][key] = _new_batter(key, order)
        inn["batter_order"].append(key)
    else:
        inn["batters"][key]["did_bat"] = True
        inn["batters"][key]["retired_hurt"] = False
    return inn["batters"][key]


def _ensure_bowler(inn: dict[str, Any], name: str) -> dict[str, Any]:
    key = name.strip()
    if key not in inn["bowlers"]:
        inn["bowlers"][key] = _new_bowler(key)
        inn["bowler_order"].append(key)
    return inn["bowlers"][key]


def _add_ball_to_over_log(inn: dict[str, Any], entry: dict[str, Any], over_index: int) -> None:
    while len(inn["overs_log"]) <= over_index:
        inn["overs_log"].append(
            {
                "over_number": len(inn["overs_log"]) + 1,
                "bowler": entry.get("bowler") or "",
                "runs": 0,
                "wickets": 0,
                "balls": [],
            }
        )
    ov = inn["overs_log"][over_index]
    ov["bowler"] = entry.get("bowler") or ov["bowler"]
    ov["runs"] += entry["total_runs"]
    if entry["is_wicket"]:
        ov["wickets"] += 1
    ov["balls"].append(entry)


def _format_dismissal(
    kind: str,
    bowler: str,
    fielder: str | None,
) -> str:
    f = (fielder or "").strip()
    b = (bowler or "").strip()
    if kind == "bowled":
        return f"b {b}" if b else "bowled"
    if kind == "caught":
        if f and b and f.lower() == b.lower():
            return f"c & b {b}"
        if f:
            return f"c {f} b {b}" if b else f"c {f}"
        return f"c & b {b}" if b else "caught"
    if kind == "lbw":
        return f"lbw b {b}" if b else "lbw"
    if kind == "stumped":
        if f:
            return f"st {f} b {b}" if b else f"st {f}"
        return f"st b {b}" if b else "stumped"
    if kind == "run_out":
        return f"run out ({f})" if f else "run out"
    if kind == "hit_wicket":
        return f"hit wicket b {b}" if b else "hit wicket"
    if kind == "retired_out":
        return "retired out"
    return kind.replace("_", " ")


def _ball_label(
    extra_type: str | None,
    bat_runs: int,
    extra_runs: int,
    is_wicket: bool,
    wicket_kind: str | None,
) -> str:
    if is_wicket and extra_type is None:
        return "W" if bat_runs == 0 else f"{bat_runs}+W"
    if extra_type == "wide":
        total = 1 + extra_runs
        suffix = "W" if is_wicket else ""
        if total == 1 and not suffix:
            return "Wd"
        return f"Wd+{extra_runs}{suffix}" if extra_runs else f"Wd+{suffix}"
    if extra_type == "no_ball":
        extra_total = bat_runs + extra_runs
        suffix = "+W" if is_wicket else ""
        if extra_total == 0:
            return f"Nb{suffix}"
        return f"Nb+{extra_total}{suffix}"
    if extra_type == "bye":
        total = extra_runs
        return f"{total}B" + ("+W" if is_wicket else "")
    if extra_type == "leg_bye":
        total = extra_runs
        return f"{total}Lb" + ("+W" if is_wicket else "")
    if extra_type == "penalty":
        return f"{extra_runs}P"
    return str(bat_runs)


def _compute_result(match_meta: dict[str, Any], innings_list: list[dict[str, Any]]) -> dict[str, Any] | None:
    if len(innings_list) < 2:
        return None
    inn1, inn2 = innings_list[-2], innings_list[-1]
    if inn2["status"] != "completed":
        return None
    is_so = bool(inn1.get("is_super_over"))
    so_num = inn1.get("super_over_number") or 1
    so_label = "Super Over" if so_num == 1 else f"Super Over {so_num}"
    target = inn1["runs"] + 1
    if inn2["runs"] >= target:
        wickets_left = max(1, inn2["max_wickets"] - inn2["wickets"])
        balls_left = max(0, inn2["max_overs"] * 6 - inn2["legal_balls"])
        suffix = "wicket" if wickets_left == 1 else "wickets"
        detail = f"with {balls_left} ball{'s' if balls_left != 1 else ''} remaining" if balls_left > 0 else ""
        if is_so:
            summary = f"{inn2['batting_team']} won the {so_label} by {wickets_left} {suffix}" + (f" ({detail})" if detail else "")
        else:
            summary = f"{inn2['batting_team']} won by {wickets_left} {suffix}" + (f" ({detail})" if detail else "")
        return {
            "winner": inn2["batting_team"],
            "summary": summary,
            "type": "win_chasing",
            "is_super_over": is_so,
        }
    if inn2["runs"] == inn1["runs"]:
        return {
            "winner": None,
            "summary": f"{so_label} Tied" if is_so else "Match Tied",
            "type": "tie",
            "is_super_over": is_so,
        }
    margin = inn1["runs"] - inn2["runs"]
    if is_so:
        summary = f"{inn1['batting_team']} won the {so_label} by {margin} run{'s' if margin != 1 else ''}"
    else:
        summary = f"{inn1['batting_team']} won by {margin} run{'s' if margin != 1 else ''}"
    return {
        "winner": inn1["batting_team"],
        "summary": summary,
        "type": "win_defending",
        "is_super_over": is_so,
    }


def _check_innings_complete(inn: dict[str, Any]) -> None:
    if inn["status"] != "in_progress":
        return
    if inn["target"] is not None and inn["runs"] >= inn["target"]:
        inn["status"] = "completed"
        inn["end_reason"] = "target_chased"
        inn["needs_new_bowler"] = False
        inn["needs_new_batter"] = False
    elif inn["wickets"] >= inn["max_wickets"]:
        inn["status"] = "completed"
        inn["end_reason"] = "all_out"
        inn["needs_new_bowler"] = False
        inn["needs_new_batter"] = False
    elif inn["legal_balls"] >= inn["max_overs"] * 6:
        inn["status"] = "completed"
        inn["end_reason"] = "overs_completed"
        inn["needs_new_bowler"] = False
        inn["needs_new_batter"] = False


def validate_event(state: dict[str, Any], event_type: str, payload: dict[str, Any]) -> str | None:
    """Validate an event against the current match state. Returns error string or None."""
    if state["status"] == "completed" and event_type not in {"note", "start_super_over"}:
        return "Match is already completed."

    if event_type == "start_super_over":
        if state["status"] != "completed" or (state.get("result") or {}).get("type") != "tie":
            return "Super Over can only be started after a tied match."
        striker = normalize_name(payload.get("striker", ""))
        non_striker = normalize_name(payload.get("non_striker", ""))
        bowler = normalize_name(payload.get("bowler", ""))
        if not striker or not non_striker or not bowler:
            return "Striker, non-striker, and bowler are required for the Super Over."
        if striker.lower() == non_striker.lower():
            return "Striker and non-striker must be different players."
        return None

    if event_type == "start_innings":
        if len(state["innings"]) % 2 == 1:
            prev_inn = state["innings"][-1]
            if prev_inn["status"] != "completed":
                return "Current innings is not complete yet."
        else:
            return "Second innings has already started."
        striker = normalize_name(payload.get("striker", ""))
        non_striker = normalize_name(payload.get("non_striker", ""))
        bowler = normalize_name(payload.get("bowler", ""))
        if not striker or not non_striker or not bowler:
            return "Striker, non-striker, and opening bowler are required."
        if striker.lower() == non_striker.lower():
            return "Striker and non-striker must be different players."
        return None

    inn_idx = state["current_innings_index"]
    if inn_idx is None or inn_idx >= len(state["innings"]):
        return "No active innings."
    inn = state["innings"][inn_idx]

    if event_type == "ball":
        if inn["status"] != "in_progress":
            return "Current innings is already completed."
        if not inn["striker"] or not inn["non_striker"]:
            return "Set both batters before recording a ball."
        if not inn["current_bowler"]:
            return "Select a bowler before recording a ball."
        if inn["needs_new_batter"]:
            return "Select the incoming batter before the next ball."
        if inn["needs_new_bowler"]:
            return "Select the next bowler for the new over."

        extra_type = payload.get("extra_type") or None
        if extra_type not in {None, "wide", "no_ball", "bye", "leg_bye", "penalty"}:
            return "Invalid extra type."
        bat_runs = int(payload.get("bat_runs", 0))
        extra_runs = int(payload.get("extra_runs", 0))
        if bat_runs < 0 or bat_runs > 12 or extra_runs < 0 or extra_runs > 12:
            return "Runs per ball must be between 0 and 12."
        if extra_type in {"wide", "bye", "leg_bye", "penalty"} and bat_runs != 0:
            return "Bat runs must be 0 on wides, byes, leg byes, or penalty runs."
        is_wicket = bool(payload.get("is_wicket", False))
        if is_wicket:
            kind = payload.get("wicket_kind") or ""
            if kind not in LEGAL_WICKET_KINDS:
                return "Invalid wicket type."
            if inn["free_hit"] and kind in {"bowled", "caught", "lbw", "stumped", "hit_wicket"}:
                return f"{kind.replace('_', ' ').title()} is not allowed on a Free Hit (only Run Out)."
            if extra_type == "wide" and kind not in {"run_out", "stumped", "hit_wicket"}:
                return "On a wide, only run out, stumped, or hit wicket can occur."
            if extra_type == "no_ball" and kind not in {"run_out", "retired_out"}:
                return "On a no-ball, only run out or retired out can occur."
            out_batter = normalize_name(payload.get("out_batter", "") or inn["striker"])
            if out_batter not in {inn["striker"], inn["non_striker"]}:
                return "Out batter must be either the striker or non-striker."
        return None

    if event_type == "set_bowler":
        if inn["status"] != "in_progress":
            return "Innings is complete."
        bowler = normalize_name(payload.get("bowler", ""))
        if not bowler:
            return "Bowler name is required."
        if inn["last_bowler"] and inn["needs_new_bowler"] and bowler.lower() == inn["last_bowler"].lower():
            return f"{bowler} just bowled the previous over. Choose another bowler."
        return None

    if event_type == "set_batter":
        if inn["status"] != "in_progress":
            return "Innings is complete."
        batter = normalize_name(payload.get("batter", ""))
        if not batter:
            return "Batter name is required."
        slot = payload.get("slot") or "auto"
        existing_other = inn["non_striker"] if slot == "striker" else inn["striker"]
        if existing_other and batter.lower() == existing_other.lower():
            return "Incoming batter cannot match the other active batter."
        existing = inn["batters"].get(batter)
        if existing and existing["is_out"]:
            return f"{batter} is already out."
        return None

    if event_type == "swap_strike":
        if inn["status"] != "in_progress" or not inn["striker"] or not inn["non_striker"]:
            return "Need two active batters to swap strike."
        return None

    if event_type == "retire_hurt":
        if inn["status"] != "in_progress":
            return "Innings is complete."
        who = payload.get("batter") or inn["striker"]
        if who not in {inn["striker"], inn["non_striker"]}:
            return "Batter must be on the pitch."
        return None

    if event_type == "end_innings":
        if inn["status"] != "in_progress":
            return "Innings is already completed."
        return None

    if event_type == "update_overs":
        new_overs = int(payload.get("overs", 0))
        if new_overs < 1 or new_overs > 100:
            return "Overs must be between 1 and 100."
        min_overs = (inn["legal_balls"] + 5) // 6
        if new_overs < min_overs:
            return f"Cannot reduce overs below {min_overs} (already bowled)."
        return None

    if event_type == "add_player":
        team = payload.get("team")
        name = normalize_name(payload.get("name", ""))
        role = (payload.get("role") or "playing").lower()
        if team not in {"A", "B"} or not name:
            return "Valid team and player name are required."
        if role not in {"playing", "impact_sub"}:
            return "Invalid player role."
        squad = state["squad_a"] if team == "A" else state["squad_b"]
        bench = state["impact_subs_a"] if team == "A" else state["impact_subs_b"]
        team_name = state["team_a"] if team == "A" else state["team_b"]
        max_players = int(state.get("players_per_side") or 11)
        max_bench = max(0, 15 - max_players)
        if any(p.lower() == name.lower() for p in squad) or any(p.lower() == name.lower() for p in bench):
            return f"{name} is already in {team_name}'s squad."
        if role == "impact_sub":
            if max_bench == 0:
                return f"No Impact Sub slots available with {max_players} players per side (max 15-member squad)."
            if len(bench) >= max_bench:
                return f"{team_name} already has {max_bench} Impact Sub{'s' if max_bench != 1 else ''} (max 15-member squad)."
        else:
            if len(squad) >= max_players:
                return f"{team_name} already has {max_players} players (Players per Side limit)."
        return None

    if event_type == "impact_sub":
        if state["status"] == "completed":
            return "Match is already completed."
        team = payload.get("team")
        if team not in {"A", "B"}:
            return "Valid team (A or B) is required."
        team_name = state["team_a"] if team == "A" else state["team_b"]
        if state.get("impact_used", {}).get(team):
            return f"{team_name} has already used their Impact Sub in this match."
        player_in = normalize_name(payload.get("player_in", ""))
        player_out = normalize_name(payload.get("player_out", ""))
        if not player_in or not player_out:
            return "Select both the incoming Impact Sub and the outgoing Playing XI player."
        squad = state["squad_a"] if team == "A" else state["squad_b"]
        bench = state["impact_subs_a"] if team == "A" else state["impact_subs_b"]
        if not any(p.lower() == player_in.lower() for p in bench):
            return f"{player_in} is not in {team_name}'s Impact Sub bench."
        if not any(p.lower() == player_out.lower() for p in squad):
            return f"{player_out} is not in {team_name}'s Playing XI."
        if inn["status"] == "in_progress":
            if inn["batting_team"] == team_name and player_out.lower() in {
                (inn["striker"] or "").lower(),
                (inn["non_striker"] or "").lower(),
            }:
                return f"Cannot replace {player_out} while currently at the crease."
            if (
                inn["bowling_team"] == team_name
                and inn["current_bowler"]
                and player_out.lower() == inn["current_bowler"].lower()
                and inn["current_over_legal_balls"] > 0
                and not inn["needs_new_bowler"]
            ):
                return f"Cannot replace {player_out} mid-over. Make the substitution at the end of the over."
        return None

    if event_type == "update_openers":
        if inn["status"] != "in_progress":
            return "Innings is complete."
        return None

    if event_type == "note":
        return None

    return f"Unknown event type: {event_type}"


def replay_match(match_row: dict[str, Any], events: list[dict[str, Any]]) -> dict[str, Any]:
    """Deterministically reconstruct the full match state from metadata + events."""
    team_a = match_row["team_a"]
    team_b = match_row["team_b"]
    overs = int(match_row["overs"])
    players_per_side = int(match_row.get("players_per_side") or 11)
    max_wickets = max(1, players_per_side - 1)
    toss_winner = match_row.get("toss_winner") or team_a
    toss_decision = match_row.get("toss_decision") or "bat"

    if (toss_winner == team_a and toss_decision == "bat") or (toss_winner == team_b and toss_decision == "bowl"):
        first_bat, first_bowl = team_a, team_b
    else:
        first_bat, first_bowl = team_b, team_a

    squad_a = list(match_row.get("squad_a") or [])
    squad_b = list(match_row.get("squad_b") or [])
    impact_subs_a = list(match_row.get("impact_subs_a") or [])
    impact_subs_b = list(match_row.get("impact_subs_b") or [])

    innings_list = [
        _new_innings(1, first_bat, first_bowl, overs, max_wickets, target=None)
    ]

    state: dict[str, Any] = {
        "id": match_row["id"],
        "match_code": match_row["match_code"],
        "title": match_row.get("title") or f"{team_a} vs {team_b}",
        "venue": match_row.get("venue") or "",
        "team_a": team_a,
        "team_b": team_b,
        "overs": overs,
        "players_per_side": players_per_side,
        "max_impact_subs": max(0, 15 - players_per_side),
        "toss_winner": toss_winner,
        "toss_decision": toss_decision,
        "squad_a": squad_a,
        "squad_b": squad_b,
        "impact_subs_a": impact_subs_a,
        "impact_subs_b": impact_subs_b,
        "impact_used": {"A": None, "B": None},
        "created_at": match_row["created_at"],
        "updated_at": match_row["updated_at"],
        "status": "live",
        "current_innings_index": 0,
        "innings": innings_list,
        "result": None,
        "version": 0,
        "event_count": len(events),
        "notes": [],
    }

    for ev in events:
        etype = ev["event_type"]
        payload = ev["payload"] or {}
        seq = ev["seq"]
        state["version"] = seq

        if etype == "add_player":
            team = payload.get("team")
            role = (payload.get("role") or "playing").lower()
            team_list = (
                (state["impact_subs_a"] if team == "A" else state["impact_subs_b"])
                if role == "impact_sub"
                else (state["squad_a"] if team == "A" else state["squad_b"])
            )
            other_list = (
                (state["squad_a"] if team == "A" else state["squad_b"])
                if role == "impact_sub"
                else (state["impact_subs_a"] if team == "A" else state["impact_subs_b"])
            )
            name = normalize_name(payload.get("name", ""))
            if (
                name
                and name.lower() not in {p.lower() for p in team_list}
                and name.lower() not in {p.lower() for p in other_list}
            ):
                team_list.append(name)
            continue

        if etype == "impact_sub":
            team = payload.get("team")
            if team in {"A", "B"}:
                squad = state["squad_a"] if team == "A" else state["squad_b"]
                bench = state["impact_subs_a"] if team == "A" else state["impact_subs_b"]
                team_name = state["team_a"] if team == "A" else state["team_b"]
                req_in = normalize_name(payload.get("player_in", ""))
                req_out = normalize_name(payload.get("player_out", ""))
                actual_in = next((p for p in bench if p.lower() == req_in.lower()), None)
                out_idx = next((i for i, p in enumerate(squad) if p.lower() == req_out.lower()), None)
                if actual_in and out_idx is not None:
                    actual_out = squad[out_idx]
                    squad[out_idx] = actual_in
                    bench[:] = [p for p in bench if p.lower() != actual_in.lower()]
                    inn = state["innings"][state["current_innings_index"]]
                    if (
                        inn["status"] == "in_progress"
                        and inn["bowling_team"] == team_name
                        and inn["current_bowler"]
                        and inn["current_bowler"].lower() == actual_out.lower()
                    ):
                        inn["current_bowler"] = None
                    over_txt = format_overs(inn["legal_balls"])
                    state["impact_used"][team] = {
                        "team": team,
                        "team_name": team_name,
                        "player_in": actual_in,
                        "player_out": actual_out,
                        "innings_number": inn["number"],
                        "over": over_txt,
                        "seq": seq,
                    }
                    inn["commentary"].insert(
                        0,
                        {
                            "seq": seq,
                            "over": over_txt,
                            "label": "SUB",
                            "text": f"IMPACT SUB ({team_name}): {actual_in} replaces {actual_out}",
                            "kind": "info",
                        },
                    )
            continue

        if etype == "note":
            text = (payload.get("text") or "").strip()
            if text:
                state["notes"].append({"seq": seq, "text": text, "at": ev.get("created_at")})
            continue

        if etype == "start_super_over":
            prev_last = state["innings"][-1]
            existing_so = sum(1 for x in state["innings"] if x.get("is_super_over")) // 2
            so_num = existing_so + 1
            # Standard cricket rule: team that batted second bats first in the Super Over
            so_inn = _new_innings(
                len(state["innings"]) + 1,
                prev_last["batting_team"],
                prev_last["bowling_team"],
                max_overs=1,
                max_wickets=min(2, max_wickets),
                target=None,
                is_super_over=True,
                super_over_number=so_num,
            )
            state["innings"].append(so_inn)
            state["current_innings_index"] = len(state["innings"]) - 1
            state["status"] = "live"
            state["result"] = None
            striker = normalize_name(payload.get("striker", ""))
            non_striker = normalize_name(payload.get("non_striker", ""))
            bowler = normalize_name(payload.get("bowler", ""))
            if striker:
                _ensure_batter(so_inn, striker)
                so_inn["striker"] = striker
                _maybe_add_to_squad(state, so_inn["batting_team"], striker)
            if non_striker:
                _ensure_batter(so_inn, non_striker)
                so_inn["non_striker"] = non_striker
                _maybe_add_to_squad(state, so_inn["batting_team"], non_striker)
            if bowler:
                _ensure_bowler(so_inn, bowler)
                so_inn["current_bowler"] = bowler
                _maybe_add_to_squad(state, so_inn["bowling_team"], bowler)
            so_inn["partnership"] = {
                "runs": 0,
                "balls": 0,
                "batter1": so_inn["striker"],
                "batter2": so_inn["non_striker"],
            }
            so_title = "Super Over" if so_num == 1 else f"Super Over {so_num}"
            so_inn["commentary"].insert(
                0,
                {
                    "seq": seq,
                    "over": "0.0",
                    "label": "SO",
                    "text": f"{so_title} begins! {striker} & {non_striker} vs {bowler} (1 over, 2 wickets)",
                    "kind": "info",
                },
            )
            continue

        if etype == "start_innings":
            if len(state["innings"]) == 1 and state["innings"][0]["status"] == "in_progress" and seq == 1:
                inn = state["innings"][0]
            elif len(state["innings"]) % 2 == 1 and state["innings"][-1]["status"] == "completed":
                prev_inn = state["innings"][-1]
                target = prev_inn["runs"] + 1
                is_so = bool(prev_inn.get("is_super_over"))
                so_num = prev_inn.get("super_over_number")
                next_inn = _new_innings(
                    len(state["innings"]) + 1,
                    prev_inn["bowling_team"],
                    prev_inn["batting_team"],
                    1 if is_so else state["overs"],
                    min(2, max_wickets) if is_so else max_wickets,
                    target=target,
                    is_super_over=is_so,
                    super_over_number=so_num,
                )
                state["innings"].append(next_inn)
                state["current_innings_index"] = len(state["innings"]) - 1
                state["status"] = "live"
                state["result"] = None
                inn = next_inn
            else:
                inn = state["innings"][state["current_innings_index"]]

            striker = normalize_name(payload.get("striker", ""))
            non_striker = normalize_name(payload.get("non_striker", ""))
            bowler = normalize_name(payload.get("bowler", ""))
            if striker:
                _ensure_batter(inn, striker)
                inn["striker"] = striker
                _maybe_add_to_squad(state, inn["batting_team"], striker)
            if non_striker:
                _ensure_batter(inn, non_striker)
                inn["non_striker"] = non_striker
                _maybe_add_to_squad(state, inn["batting_team"], non_striker)
            if bowler:
                _ensure_bowler(inn, bowler)
                inn["current_bowler"] = bowler
                _maybe_add_to_squad(state, inn["bowling_team"], bowler)
            inn["partnership"] = {
                "runs": 0,
                "balls": 0,
                "batter1": inn["striker"],
                "batter2": inn["non_striker"],
            }
            inn["commentary"].insert(
                0,
                {
                    "seq": seq,
                    "over": format_overs(inn["legal_balls"]),
                    "label": "START",
                    "text": f"Innings {inn['number']} begins — {striker} & {non_striker} vs {bowler}",
                    "kind": "info",
                },
            )
            continue

        inn = state["innings"][state["current_innings_index"]]

        if etype == "update_openers":
            striker = normalize_name(payload.get("striker", ""))
            non_striker = normalize_name(payload.get("non_striker", ""))
            bowler = normalize_name(payload.get("bowler", ""))
            if striker:
                _ensure_batter(inn, striker)
                inn["striker"] = striker
                _maybe_add_to_squad(state, inn["batting_team"], striker)
            if non_striker:
                _ensure_batter(inn, non_striker)
                inn["non_striker"] = non_striker
                _maybe_add_to_squad(state, inn["batting_team"], non_striker)
            if bowler:
                _ensure_bowler(inn, bowler)
                inn["current_bowler"] = bowler
                inn["needs_new_bowler"] = False
                _maybe_add_to_squad(state, inn["bowling_team"], bowler)
            if inn["partnership"]["batter1"] is None and inn["striker"] and inn["non_striker"]:
                inn["partnership"]["batter1"] = inn["striker"]
                inn["partnership"]["batter2"] = inn["non_striker"]
            continue

        if etype == "set_bowler":
            bowler = normalize_name(payload.get("bowler", ""))
            if bowler:
                _ensure_bowler(inn, bowler)
                inn["current_bowler"] = bowler
                inn["needs_new_bowler"] = False
                _maybe_add_to_squad(state, inn["bowling_team"], bowler)
            continue

        if etype == "set_batter":
            batter = normalize_name(payload.get("batter", ""))
            slot = payload.get("slot") or "auto"
            if batter:
                _ensure_batter(inn, batter)
                _maybe_add_to_squad(state, inn["batting_team"], batter)
                if slot == "striker" or (slot == "auto" and not inn["striker"]):
                    inn["striker"] = batter
                elif slot == "non_striker" or (slot == "auto" and not inn["non_striker"]):
                    inn["non_striker"] = batter
                else:
                    inn["striker"] = batter
                inn["needs_new_batter"] = not (inn["striker"] and inn["non_striker"])
                if not inn["needs_new_batter"]:
                    inn["partnership"] = {
                        "runs": 0,
                        "balls": 0,
                        "batter1": inn["striker"],
                        "batter2": inn["non_striker"],
                    }
            continue

        if etype == "swap_strike":
            inn["striker"], inn["non_striker"] = inn["non_striker"], inn["striker"]
            continue

        if etype == "retire_hurt":
            who = payload.get("batter") or inn["striker"]
            if who in inn["batters"]:
                inn["batters"][who]["retired_hurt"] = True
                inn["batters"][who]["dismissal"] = "retired hurt"
            if inn["striker"] == who:
                inn["striker"] = None
            elif inn["non_striker"] == who:
                inn["non_striker"] = None
            inn["needs_new_batter"] = True
            inn["commentary"].insert(
                0,
                {
                    "seq": seq,
                    "over": format_overs(inn["legal_balls"]),
                    "label": "RH",
                    "text": f"{who} retired hurt",
                    "kind": "info",
                },
            )
            continue

        if etype == "update_overs":
            new_overs = int(payload.get("overs", state["overs"]))
            state["overs"] = new_overs
            inn["max_overs"] = new_overs
            _check_innings_complete(inn)
            _sync_match_status(state)
            continue

        if etype == "end_innings":
            inn["status"] = "completed"
            inn["end_reason"] = payload.get("reason") or "declared"
            inn["needs_new_bowler"] = False
            inn["needs_new_batter"] = False
            inn["commentary"].insert(
                0,
                {
                    "seq": seq,
                    "over": format_overs(inn["legal_balls"]),
                    "label": "END",
                    "text": f"Innings {inn['number']} ended ({inn['runs']}/{inn['wickets']} in {format_overs(inn['legal_balls'])} ov)",
                    "kind": "info",
                },
            )
            _sync_match_status(state)
            continue

        if etype == "ball":
            _apply_ball(state, inn, seq, payload)

    # Enrich computed fields for the API / UI
    for inn in state["innings"]:
        inn["overs_display"] = format_overs(inn["legal_balls"])
        inn["run_rate"] = safe_rate(inn["runs"], inn["legal_balls"])
        max_balls = inn["max_overs"] * 6
        inn["balls_remaining"] = max(0, max_balls - inn["legal_balls"])
        if inn["target"] is not None:
            inn["runs_needed"] = max(0, inn["target"] - inn["runs"])
            inn["required_run_rate"] = (
                safe_rate(inn["runs_needed"], inn["balls_remaining"])
                if inn["runs_needed"] > 0 and inn["balls_remaining"] > 0
                else 0.0
            )
        else:
            inn["runs_needed"] = None
            inn["required_run_rate"] = None
        inn["projected_score"] = (
            round(inn["run_rate"] * inn["max_overs"]) if inn["legal_balls"] >= 6 else None
        )
        # Build team-scoped lookup sets for Impact Sub tags
        bat_impact_in: set[str] = set()
        bat_impact_out: set[str] = set()
        bowl_impact_in: set[str] = set()
        bowl_impact_out: set[str] = set()
        for info in (state.get("impact_used") or {}).values():
            if not info:
                continue
            if info["team_name"] == inn["batting_team"]:
                bat_impact_in.add(info["player_in"].lower())
                bat_impact_out.add(info["player_out"].lower())
            if info["team_name"] == inn["bowling_team"]:
                bowl_impact_in.add(info["player_in"].lower())
                bowl_impact_out.add(info["player_out"].lower())

        # Batter table list
        batters_list = []
        for name in inn["batter_order"]:
            b = deepcopy(inn["batters"][name])
            b["strike_rate"] = safe_strike_rate(b["runs"], b["balls"])
            b["is_striker"] = name == inn["striker"] and inn["status"] == "in_progress"
            b["is_non_striker"] = name == inn["non_striker"] and inn["status"] == "in_progress"
            b["is_impact_in"] = name.lower() in bat_impact_in
            b["is_impact_out"] = name.lower() in bat_impact_out
            batters_list.append(b)
        inn["batters_list"] = batters_list
        # Bowler table list
        bowlers_list = []
        for name in inn["bowler_order"]:
            bw = deepcopy(inn["bowlers"][name])
            bw["overs_display"] = format_overs(bw["legal_balls"])
            bw["economy"] = safe_rate(bw["runs"], bw["legal_balls"])
            bw["is_current"] = name == inn["current_bowler"] and inn["status"] == "in_progress"
            bw["is_impact_in"] = name.lower() in bowl_impact_in
            bw["is_impact_out"] = name.lower() in bowl_impact_out
            bowlers_list.append(bw)
        inn["bowlers_list"] = bowlers_list
        # Current over balls
        current_over_index = inn["legal_balls"] // 6
        if inn["needs_new_bowler"] and inn["overs_log"]:
            inn["current_over_balls"] = inn["overs_log"][-1]["balls"]
        elif current_over_index < len(inn["overs_log"]):
            inn["current_over_balls"] = inn["overs_log"][current_over_index]["balls"]
        else:
            inn["current_over_balls"] = []

    state["awards"] = compute_match_awards(state)
    return state


def _maybe_add_to_squad(state: dict[str, Any], team_name: str, player: str) -> None:
    if not player:
        return
    if team_name == state["team_a"]:
        target = state["squad_a"]
        bench = state["impact_subs_a"]
    elif team_name == state["team_b"]:
        target = state["squad_b"]
        bench = state["impact_subs_b"]
    else:
        return
    lower = player.lower()
    if lower in {p.lower() for p in target} or lower in {p.lower() for p in bench}:
        return
    target.append(player)


def _apply_ball(state: dict[str, Any], inn: dict[str, Any], seq: int, payload: dict[str, Any]) -> None:
    extra_type = payload.get("extra_type") or None
    bat_runs = int(payload.get("bat_runs", 0))
    extra_runs = int(payload.get("extra_runs", 0))
    is_wicket = bool(payload.get("is_wicket", False))
    wicket_kind = payload.get("wicket_kind") or None
    fielder = normalize_name(payload.get("fielder", "")) or None
    next_batter = normalize_name(payload.get("next_batter", "")) or None
    out_batter = normalize_name(payload.get("out_batter", "") or inn["striker"] or "")
    run_reason = " ".join((payload.get("run_reason") or "").strip().split())[:80] or None
    was_free_hit = bool(inn["free_hit"])

    striker_name = inn["striker"]
    non_striker_name = inn["non_striker"]
    bowler_name = inn["current_bowler"]

    striker = _ensure_batter(inn, striker_name)
    bowler = _ensure_bowler(inn, bowler_name)

    is_legal = extra_type not in {"wide", "no_ball", "penalty"}
    over_index = inn["legal_balls"] // 6
    ball_in_over_before = inn["legal_balls"] % 6

    # Runs calculation
    if extra_type == "wide":
        penalty = 1
        wide_total = penalty + extra_runs
        total_runs = wide_total
        bowler_charged = wide_total
        running_runs = extra_runs
        inn["extras"]["wides"] += wide_total
        inn["extras"]["total"] += wide_total
        bowler["wides"] += 1
        inn["current_over_had_extra"] = True
        inn["free_hit"] = was_free_hit  # Free hit persists after a wide
    elif extra_type == "no_ball":
        penalty = 1
        total_runs = penalty + bat_runs + extra_runs
        # Bat runs + no-ball penalty charged to bowler; bye/leg-bye off a no-ball not charged
        bowler_charged = penalty + bat_runs
        running_runs = bat_runs + extra_runs
        inn["extras"]["no_balls"] += penalty
        if extra_runs > 0:
            inn["extras"]["byes"] += extra_runs
            inn["extras"]["total"] += extra_runs
        inn["extras"]["total"] += penalty
        bowler["no_balls"] += 1
        striker["runs"] += bat_runs
        striker["balls"] += 1  # Standard MCC/ICC: ball faced counts on no-ball
        if bat_runs == 4:
            striker["fours"] += 1
        elif bat_runs == 6:
            striker["sixes"] += 1
        inn["current_over_had_extra"] = True
        inn["free_hit"] = True
    elif extra_type == "bye":
        total_runs = extra_runs
        bowler_charged = 0
        running_runs = extra_runs
        inn["extras"]["byes"] += extra_runs
        inn["extras"]["total"] += extra_runs
        striker["balls"] += 1
        inn["free_hit"] = False
    elif extra_type == "leg_bye":
        total_runs = extra_runs
        bowler_charged = 0
        running_runs = extra_runs
        inn["extras"]["leg_byes"] += extra_runs
        inn["extras"]["total"] += extra_runs
        striker["balls"] += 1
        inn["free_hit"] = False
    elif extra_type == "penalty":
        total_runs = extra_runs
        bowler_charged = 0
        running_runs = 0
        inn["extras"]["penalty"] += extra_runs
        inn["extras"]["total"] += extra_runs
        inn["free_hit"] = was_free_hit
    else:
        total_runs = bat_runs
        bowler_charged = bat_runs
        running_runs = bat_runs
        striker["runs"] += bat_runs
        striker["balls"] += 1
        if bat_runs == 4:
            striker["fours"] += 1
        elif bat_runs == 6:
            striker["sixes"] += 1
        if bat_runs == 0 and not is_wicket:
            bowler["dots"] += 1
        inn["free_hit"] = False

    inn["runs"] += total_runs
    bowler["runs"] += bowler_charged
    inn["current_over_runs"] += bowler_charged
    inn["partnership"]["runs"] += total_runs

    if is_legal:
        inn["legal_balls"] += 1
        inn["current_over_legal_balls"] += 1
        bowler["legal_balls"] += 1
        inn["partnership"]["balls"] += 1

    over_label = format_overs(inn["legal_balls"] if is_legal else inn["legal_balls"])
    label = _ball_label(extra_type, bat_runs, extra_runs, is_wicket, wicket_kind)

    # Human-readable commentary text
    if is_wicket:
        dismissal_desc = _format_dismissal(wicket_kind or "out", bowler_name, fielder)
        comm_text = f"WICKET! {out_batter} {dismissal_desc}"
        if total_runs > 0:
            comm_text += f" ({total_runs} run{'s' if total_runs != 1 else ''})"
        kind = "wicket"
    elif extra_type == "wide":
        comm_text = f"{bowler_name} to {striker_name} — Wide" + (f" (+{extra_runs} run{'s' if extra_runs != 1 else ''})" if extra_runs else "")
        kind = "extra"
    elif extra_type == "no_ball":
        comm_text = f"{bowler_name} to {striker_name} — No Ball!" + (f" +{bat_runs + extra_runs} run{'s' if (bat_runs + extra_runs) != 1 else ''} — FREE HIT next" if (bat_runs + extra_runs) else " — FREE HIT next")
        kind = "extra"
    elif extra_type in {"bye", "leg_bye"}:
        name = "Bye" if extra_type == "bye" else "Leg Bye"
        comm_text = f"{bowler_name} to {striker_name} — {extra_runs} {name}{'s' if extra_runs != 1 else ''}"
        kind = "extra"
    elif extra_type == "penalty":
        reason_suffix = f" ({run_reason})" if run_reason else ""
        comm_text = f"Penalty! {extra_runs} extra run{'s' if extra_runs != 1 else ''}{reason_suffix}"
        kind = "extra"
    elif bat_runs == 6:
        comm_text = f"SIX! {striker_name} launches {bowler_name} over the boundary!"
        kind = "six"
    elif bat_runs == 4:
        comm_text = f"FOUR! {striker_name} finds the rope off {bowler_name}"
        kind = "four"
    elif bat_runs == 0:
        comm_text = f"{bowler_name} to {striker_name} — no run"
        kind = "dot"
    else:
        comm_text = f"{bowler_name} to {striker_name} — {bat_runs} run{'s' if bat_runs != 1 else ''}"
        kind = "run"

    if run_reason and extra_type != "penalty":
        comm_text += f" — {run_reason}"

    ball_entry = {
        "seq": seq,
        "over": over_label,
        "over_number": over_index + 1,
        "ball_in_over": (ball_in_over_before + 1) if is_legal else ball_in_over_before,
        "label": label,
        "kind": kind,
        "bowler": bowler_name,
        "striker": striker_name,
        "total_runs": total_runs,
        "bat_runs": bat_runs,
        "extra_type": extra_type,
        "extra_runs": extra_runs,
        "run_reason": run_reason,
        "is_legal": is_legal,
        "is_wicket": is_wicket,
        "wicket_kind": wicket_kind,
        "out_batter": out_batter if is_wicket else None,
        "fielder": fielder,
        "free_hit": was_free_hit,
    }
    _add_ball_to_over_log(inn, ball_entry, over_index)
    inn["recent_balls"] = (inn["recent_balls"] + [ball_entry])[-18:]
    inn["commentary"].insert(
        0,
        {
            "seq": seq,
            "over": over_label,
            "label": label,
            "text": comm_text,
            "kind": kind,
            "run_reason": run_reason,
        },
    )

    # Wicket handling
    if is_wicket:
        inn["wickets"] += 1
        if wicket_kind in BOWLER_CREDITED_WICKETS:
            bowler["wickets"] += 1
        victim = _ensure_batter(inn, out_batter)
        victim["is_out"] = True
        victim["dismissal"] = _format_dismissal(wicket_kind or "out", bowler_name, fielder)
        inn["fall_of_wickets"].append(
            {
                "wicket": inn["wickets"],
                "runs": inn["runs"],
                "over": over_label,
                "batter": out_batter,
                "dismissal": victim["dismissal"],
            }
        )

    # Rotate strike on odd running runs
    if running_runs % 2 == 1:
        inn["striker"], inn["non_striker"] = inn["non_striker"], inn["striker"]

    # Optional explicit cross on run_out
    if is_wicket and payload.get("crossed"):
        inn["striker"], inn["non_striker"] = inn["non_striker"], inn["striker"]

    # Place incoming batter / mark needs_new_batter
    if is_wicket and inn["wickets"] < inn["max_wickets"]:
        if inn["striker"] == out_batter:
            inn["striker"] = None
        elif inn["non_striker"] == out_batter:
            inn["non_striker"] = None

        if next_batter:
            _ensure_batter(inn, next_batter)
            _maybe_add_to_squad(state, inn["batting_team"], next_batter)
            if inn["striker"] is None:
                inn["striker"] = next_batter
            else:
                inn["non_striker"] = next_batter
            inn["needs_new_batter"] = False
            inn["partnership"] = {
                "runs": 0,
                "balls": 0,
                "batter1": inn["striker"],
                "batter2": inn["non_striker"],
            }
        else:
            inn["needs_new_batter"] = True

    # End of over check
    if is_legal and inn["current_over_legal_balls"] >= 6:
        if inn["current_over_runs"] == 0 and not inn["current_over_had_extra"]:
            bowler["maidens"] += 1
        inn["current_over_runs"] = 0
        inn["current_over_had_extra"] = False
        inn["current_over_legal_balls"] = 0
        inn["last_bowler"] = bowler_name
        inn["striker"], inn["non_striker"] = inn["non_striker"], inn["striker"]
        if inn["legal_balls"] < inn["max_overs"] * 6 and inn["wickets"] < inn["max_wickets"]:
            inn["needs_new_bowler"] = True
            inn["current_bowler"] = None

    _check_innings_complete(inn)
    _sync_match_status(state)


def _sync_match_status(state: dict[str, Any]) -> None:
    if len(state["innings"]) % 2 == 1:
        if state["innings"][-1]["status"] == "completed":
            state["status"] = "innings_break"
            state["result"] = None
        else:
            state["status"] = "live"
            state["result"] = None
    else:
        last_inn = state["innings"][-1]
        if last_inn["status"] == "completed":
            state["status"] = "completed"
            state["result"] = _compute_result(state, state["innings"])
        else:
            state["status"] = "live"
            state["result"] = None


def compute_match_awards(state: dict[str, Any]) -> dict[str, Any]:
    """Compute score-based match awards across all innings.

    Returns dict with keys:
      - list: ordered list of 7 award dicts (motm, game_changer, best_batter,
              best_bowler, most_dots, most_sixes, most_fours)
      - by_key: mapping from award key -> award dict
      - players: MVP breakdown sorted by points desc
    """
    players: dict[tuple[str, str], dict[str, Any]] = {}
    winner = (state.get("result") or {}).get("winner")

    def get_player(team: str, name: str) -> dict[str, Any]:
        key = (team, name.strip().lower())
        if key not in players:
            players[key] = {
                "name": name.strip(),
                "team": team,
                "runs": 0,
                "balls": 0,
                "fours": 0,
                "sixes": 0,
                "is_out": False,
                "did_bat": False,
                "legal_balls": 0,
                "maidens": 0,
                "runs_conceded": 0,
                "wickets": 0,
                "dots": 0,
                "did_bowl": False,
                "inn2_runs": 0,
                "inn2_wickets": 0,
                "inn2_dots": 0,
            }
        return players[key]

    # Main match innings only for official awards (ICC/IPL Super Over convention)
    innings_list = [inn for inn in (state.get("innings") or []) if not inn.get("is_super_over")]
    if not innings_list:
        innings_list = state.get("innings") or []
    is_close_match = False
    if state.get("status") == "completed" and len(innings_list) == 2:
        inn1, inn2 = innings_list[0], innings_list[1]
        margin = inn1["runs"] - inn2["runs"]
        wkts_left = max(0, inn2["max_wickets"] - inn2["wickets"])
        balls_left = max(0, inn2["max_overs"] * 6 - inn2["legal_balls"])
        is_close_match = (0 <= margin <= 20) or (inn2["runs"] > inn1["runs"] and (wkts_left <= 3 or balls_left <= 6))

    for inn in innings_list:
        inn_num = inn.get("number", 1)
        bat_team = inn.get("batting_team", "")
        bowl_team = inn.get("bowling_team", "")
        for b in inn.get("batters_list") or []:
            p = get_player(bat_team, b["name"])
            p["did_bat"] = True
            p["runs"] += int(b.get("runs") or 0)
            p["balls"] += int(b.get("balls") or 0)
            p["fours"] += int(b.get("fours") or 0)
            p["sixes"] += int(b.get("sixes") or 0)
            p["is_out"] = p["is_out"] or bool(b.get("is_out"))
            if inn_num == 2:
                p["inn2_runs"] += int(b.get("runs") or 0)
        for bw in inn.get("bowlers_list") or []:
            p = get_player(bowl_team, bw["name"])
            p["did_bowl"] = True
            p["legal_balls"] += int(bw.get("legal_balls") or 0)
            p["maidens"] += int(bw.get("maidens") or 0)
            p["runs_conceded"] += int(bw.get("runs") or 0)
            p["wickets"] += int(bw.get("wickets") or 0)
            p["dots"] += int(bw.get("dots") or 0)
            if inn_num == 2:
                p["inn2_wickets"] += int(bw.get("wickets") or 0)
                p["inn2_dots"] += int(bw.get("dots") or 0)

    scored: list[dict[str, Any]] = []
    for p in players.values():
        sr = safe_strike_rate(p["runs"], p["balls"])
        econ = safe_rate(p["runs_conceded"], p["legal_balls"])

        bat_pts = p["runs"] * 1.0 + p["fours"] * 0.5 + p["sixes"] * 1.0
        if p["balls"] >= 6:
            if sr >= 150:
                bat_pts += 4.0
            elif sr >= 120:
                bat_pts += 2.0
        if p["runs"] >= 100:
            bat_pts += 12.0
        elif p["runs"] >= 50:
            bat_pts += 6.0

        bowl_pts = p["wickets"] * 20.0 + p["maidens"] * 8.0 + p["dots"] * 1.0
        if p["legal_balls"] >= 6:
            if econ <= 5.0:
                bowl_pts += 6.0
            elif econ <= 7.0:
                bowl_pts += 3.0
            elif econ >= 12.0:
                bowl_pts -= 3.0
        if p["wickets"] >= 5:
            bowl_pts += 12.0
        elif p["wickets"] >= 3:
            bowl_pts += 6.0

        win_bonus = 8.0 if (winner and p["team"] == winner) else 0.0
        mvp_points = round(bat_pts + bowl_pts + win_bonus, 1)

        # Game-changer score highlights explosive boundaries, breakthroughs, and close-finish pressure
        sr_factor = 1.25 if (p["balls"] >= 4 and sr >= 150) else (1.1 if (p["balls"] >= 4 and sr >= 125) else 1.0)
        gc_bat = (p["runs"] * 0.8 + p["fours"] * 1.5 + p["sixes"] * 2.5) * sr_factor
        gc_bowl = p["wickets"] * 22.0 + p["dots"] * 1.2 + p["maidens"] * 6.0
        if p["legal_balls"] >= 6 and econ <= 6.0:
            gc_bowl += 5.0
        clutch_bonus = 0.0
        if is_close_match and winner and p["team"] == winner:
            if p["inn2_wickets"] > 0 or p["inn2_runs"] >= 15:
                clutch_bonus = 10.0 + p["inn2_wickets"] * 4.0 + p["inn2_runs"] * 0.2
        game_changer_points = round(gc_bat + gc_bowl + clutch_bonus, 1)

        p["strike_rate"] = sr
        p["economy"] = econ
        p["overs_display"] = format_overs(p["legal_balls"])
        p["mvp_points"] = mvp_points
        p["game_changer_points"] = game_changer_points
        scored.append(p)

    def fmt_combo_stat(p: dict[str, Any], pts_label: str) -> str:
        parts: list[str] = []
        if p["did_bat"] and (p["runs"] > 0 or p["balls"] > 0):
            star = "" if p["is_out"] else "*"
            parts.append(f"{p['runs']}{star} ({p['balls']})")
        if p["did_bowl"] and p["legal_balls"] > 0:
            parts.append(f"{p['wickets']}/{p['runs_conceded']} ({p['overs_display']} ov)")
        parts.append(pts_label)
        return " · ".join(parts)

    def make_award(key: str, title: str, winner_p: dict[str, Any] | None, stat: str, empty_msg: str) -> dict[str, Any]:
        if not winner_p:
            return {
                "key": key,
                "title": title,
                "name": None,
                "team": None,
                "stat": empty_msg,
                "has_winner": False,
            }
        return {
            "key": key,
            "title": title,
            "name": winner_p["name"],
            "team": winner_p["team"],
            "stat": stat,
            "has_winner": True,
        }

    # 1. Man of the Match
    motm_candidates = [p for p in scored if p["did_bat"] or p["did_bowl"]]
    motm_sorted = sorted(
        motm_candidates,
        key=lambda p: (
            p["mvp_points"],
            1 if (winner and p["team"] == winner) else 0,
            p["runs"],
            p["wickets"],
            -p["runs_conceded"],
        ),
        reverse=True,
    )
    motm = motm_sorted[0] if motm_sorted else None
    motm_award = make_award(
        "motm",
        "Man of the Match",
        motm,
        fmt_combo_stat(motm, f"{motm['mvp_points']:.1f} pts") if motm else "",
        "No performance data yet",
    )

    # 2. Game Changer (prefers a distinct player from Man of the Match when available)
    gc_sorted = sorted(
        motm_candidates,
        key=lambda p: (
            p["game_changer_points"],
            p["wickets"],
            p["sixes"] * 6 + p["fours"] * 4,
            p["runs"],
        ),
        reverse=True,
    )
    gc = None
    if gc_sorted:
        motm_id = (motm["team"], motm["name"].lower()) if motm else None
        gc = next((p for p in gc_sorted if (p["team"], p["name"].lower()) != motm_id), gc_sorted[0])
    gc_award = make_award(
        "game_changer",
        "Game Changer",
        gc,
        fmt_combo_stat(gc, f"Impact {gc['game_changer_points']:.1f}") if gc else "",
        "No performance data yet",
    )

    # 3. Best Batter
    batters = [p for p in scored if p["did_bat"] and (p["runs"] > 0 or p["balls"] > 0)]
    best_bat = max(
        batters,
        key=lambda p: (p["runs"], 0 if p["is_out"] else 1, -p["balls"], p["sixes"] * 6 + p["fours"] * 4),
    ) if batters else None
    best_bat_stat = ""
    if best_bat:
        star = "" if best_bat["is_out"] else "*"
        best_bat_stat = f"{best_bat['runs']}{star} ({best_bat['balls']}) · SR {best_bat['strike_rate']:.1f} · {best_bat['fours']}×4, {best_bat['sixes']}×6"
    best_bat_award = make_award("best_batter", "Best Batter", best_bat, best_bat_stat, "No batting data yet")

    # 4. Best Bowler
    bowlers = [p for p in scored if p["did_bowl"] and p["legal_balls"] > 0]
    best_bowl = max(
        bowlers,
        key=lambda p: (p["wickets"], -p["runs_conceded"], p["dots"], p["legal_balls"]),
    ) if bowlers else None
    best_bowl_stat = ""
    if best_bowl:
        best_bowl_stat = f"{best_bowl['wickets']}/{best_bowl['runs_conceded']} ({best_bowl['overs_display']} ov) · Econ {best_bowl['economy']:.2f}"
    best_bowl_award = make_award("best_bowler", "Best Bowler", best_bowl, best_bowl_stat, "No bowling data yet")

    # 5. Most Dot Balls
    dot_bowlers = [p for p in bowlers if p["dots"] > 0]
    most_dots = max(
        dot_bowlers,
        key=lambda p: (p["dots"], -p["runs_conceded"], p["wickets"], -p["economy"]),
    ) if dot_bowlers else None
    most_dots_stat = (
        f"{most_dots['dots']} dot{'s' if most_dots['dots'] != 1 else ''} · {most_dots['overs_display']} ov · Econ {most_dots['economy']:.2f}"
        if most_dots else ""
    )
    most_dots_award = make_award("most_dots", "Most Dot Balls", most_dots, most_dots_stat, "No dot balls bowled")

    # 6. Most Sixes
    six_hitters = [p for p in batters if p["sixes"] > 0]
    most_sixes = max(
        six_hitters,
        key=lambda p: (p["sixes"], p["runs"], p["strike_rate"]),
    ) if six_hitters else None
    most_sixes_stat = (
        f"{most_sixes['sixes']} six{'es' if most_sixes['sixes'] != 1 else ''} · {most_sixes['runs']} ({most_sixes['balls']})"
        if most_sixes else ""
    )
    most_sixes_award = make_award("most_sixes", "Most Sixes", most_sixes, most_sixes_stat, "No sixes hit")

    # 7. Most Fours
    four_hitters = [p for p in batters if p["fours"] > 0]
    most_fours = max(
        four_hitters,
        key=lambda p: (p["fours"], p["runs"], p["strike_rate"]),
    ) if four_hitters else None
    most_fours_stat = (
        f"{most_fours['fours']} four{'s' if most_fours['fours'] != 1 else ''} · {most_fours['runs']} ({most_fours['balls']})"
        if most_fours else ""
    )
    most_fours_award = make_award("most_fours", "Most Fours", most_fours, most_fours_stat, "No fours hit")

    awards_list = [
        motm_award,
        gc_award,
        best_bat_award,
        best_bowl_award,
        most_dots_award,
        most_sixes_award,
        most_fours_award,
    ]
    return {
        "list": awards_list,
        "by_key": {a["key"]: a for a in awards_list},
    }


def build_summary(state: dict[str, Any]) -> dict[str, Any]:
    """Lightweight match summary for dashboard cards & live previews."""
    innings_summaries = []
    for inn in state["innings"]:
        innings_summaries.append(
            {
                "number": inn["number"],
                "label": inn.get("label") or f"Innings {inn['number']}",
                "is_super_over": bool(inn.get("is_super_over")),
                "super_over_number": inn.get("super_over_number"),
                "batting_team": inn["batting_team"],
                "bowling_team": inn["bowling_team"],
                "runs": inn["runs"],
                "wickets": inn["wickets"],
                "overs": inn["overs_display"],
                "max_overs": inn["max_overs"],
                "run_rate": inn["run_rate"],
                "target": inn["target"],
                "status": inn["status"],
            }
        )
    active = state["innings"][state["current_innings_index"]]
    return {
        "id": state["id"],
        "match_code": state["match_code"],
        "title": state["title"],
        "venue": state["venue"],
        "team_a": state["team_a"],
        "team_b": state["team_b"],
        "overs": state["overs"],
        "status": state["status"],
        "result": state["result"],
        "innings": innings_summaries,
        "active_batting_team": active["batting_team"],
        "active_runs": active["runs"],
        "active_wickets": active["wickets"],
        "active_overs": active["overs_display"],
        "version": state["version"],
        "created_at": state["created_at"],
        "updated_at": state["updated_at"],
    }

