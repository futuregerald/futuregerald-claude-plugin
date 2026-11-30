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
    if result.returncode != 0:
        raise PulsedError((result.stderr or result.stdout or "").strip() or
                          f"pulsed team show {slug} exited {result.returncode}")
    try:
        return json.loads(result.stdout).get("members") or []
    except ValueError as error:
        raise PulsedError(f"pulsed team show {slug} returned invalid JSON: {error}")


def load(teams, runner=subprocess.run):
    roster, seen = [], set()
    for slug in teams:
        for member in _team_members(slug, runner):
            if member.get("status", "active") != "active" or member.get("handle") in seen:
                continue
            seen.add(member.get("handle"))
            roster.append({
                "name": member.get("name") or member.get("handle"),
                "github": member.get("github_login") or "",
                "role": member.get("role") or "",
                "jira_account_id": member.get("tracker_account_id") or None,
            })
    return roster


def github_handles(roster):
    return [person["github"] for person in roster if person["github"]]
