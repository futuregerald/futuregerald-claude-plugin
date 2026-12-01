import json
import subprocess


class PulsedError(Exception):
    pass


def _team_members(slug, runner):
    try:
        result = runner(["pulsed", "team", "show", slug, "--json"],
                        capture_output=True, text=True)
    except FileNotFoundError:
        raise PulsedError("pulsed not found on PATH")
    except OSError as error:
        raise PulsedError(f"cannot run pulsed: {error}")
    if result.returncode != 0:
        raise PulsedError((result.stderr or result.stdout or "").strip() or
                          f"pulsed team show {slug} exited {result.returncode}")
    try:
        team = json.loads(result.stdout)
    except ValueError as error:
        raise PulsedError(f"pulsed team show {slug} returned invalid JSON: {error}")
    members = team.get("members") if isinstance(team, dict) else None
    if not isinstance(members, list) or not all(isinstance(m, dict) for m in members):
        raise PulsedError(f"pulsed team show {slug} returned unexpected JSON")
    return members


def load(teams, runner=subprocess.run):
    roster, seen = [], set()
    for slug in teams:
        for member in _team_members(slug, runner):
            identity = member.get("handle") or member.get("name")
            if not identity or member.get("status") == "departed" or identity in seen:
                continue
            seen.add(identity)
            roster.append({
                "name": member.get("name") or member["handle"],
                "github": member.get("github_login") or "",
                "role": member.get("role") or "",
                "jira_account_id": member.get("tracker_account_id") or None,
            })
    return roster


def github_handles(roster):
    return [person["github"] for person in roster if person["github"]]
