import json
from types import SimpleNamespace

import pytest

import pulsed_roster


def _member(handle, name, github_login="", account_id="", status="active", role="engineer"):
    return {"handle": handle, "name": name, "github_login": github_login,
            "tracker_account_id": account_id, "status": status, "role": role}


TEAMS = {
    "core": {"slug": "core", "members": [
        _member("alice", "Alice Example", "alice", "acc-1", role="engineering manager"),
        _member("bob", "Bob Example", "Bob-GH", "acc-2"),
        _member("gone", "Gone Example", "gone", "acc-9", status="departed"),
    ]},
    "tools": {"slug": "tools", "members": [
        _member("alice", "Alice Example", "alice", "acc-1", role="engineering manager"),
        _member("rae", "Rae Example", "", "acc-3", role="research"),
    ]},
}


def _runner(calls=None, teams=TEAMS):
    def run(cmd, **kwargs):
        if calls is not None:
            calls.append(list(cmd))
        slug = cmd[cmd.index("show") + 1]
        if slug not in teams:
            return SimpleNamespace(returncode=1, stdout="", stderr=f"no team {slug}")
        return SimpleNamespace(returncode=0, stdout=json.dumps(teams[slug]), stderr="")
    return run


def test_load_reads_each_team_through_pulsed_json():
    calls = []
    pulsed_roster.load(["core", "tools"], runner=_runner(calls))
    assert calls == [["pulsed", "team", "show", "core", "--json"],
                     ["pulsed", "team", "show", "tools", "--json"]]


def test_load_merges_teams_once_per_person_and_drops_departed():
    roster = pulsed_roster.load(["core", "tools"], runner=_runner())
    assert [person["name"] for person in roster] == ["Alice Example", "Bob Example", "Rae Example"]


def test_load_maps_fields_to_the_markdown_roster_shape():
    roster = pulsed_roster.load(["core"], runner=_runner())
    assert roster[1] == {"name": "Bob Example", "github": "Bob-GH", "role": "engineer",
                         "jira_account_id": "acc-2"}


def test_person_without_a_github_login_has_an_empty_handle():
    roster = pulsed_roster.load(["tools"], runner=_runner())
    rae = next(person for person in roster if person["name"] == "Rae Example")
    assert rae["github"] == ""
    assert rae["jira_account_id"] == "acc-3"


def test_missing_account_id_is_none():
    teams = {"core": {"slug": "core", "members": [_member("x", "X Example", "x", "")]}}
    assert pulsed_roster.load(["core"], runner=_runner(teams=teams))[0]["jira_account_id"] is None


def test_unknown_team_raises_with_pulsed_error():
    with pytest.raises(pulsed_roster.PulsedError, match="no team nope"):
        pulsed_roster.load(["nope"], runner=_runner())


def test_missing_pulsed_binary_raises():
    def run(cmd, **kwargs):
        raise FileNotFoundError("pulsed")
    with pytest.raises(pulsed_roster.PulsedError, match="pulsed not found"):
        pulsed_roster.load(["core"], runner=run)


def test_github_handles_skips_people_without_one():
    roster = pulsed_roster.load(["core", "tools"], runner=_runner())
    assert pulsed_roster.github_handles(roster) == ["alice", "Bob-GH"]


def test_members_on_leave_stay_on_the_roster():
    teams = {"core": {"slug": "core", "members": [_member("x", "X Example", "x", status="on_leave")]}}
    assert [p["name"] for p in pulsed_roster.load(["core"], runner=_runner(teams=teams))] == [
        "X Example"]


def test_members_without_a_handle_are_kept_apart_by_name():
    teams = {"core": {"slug": "core", "members": [
        {"name": "One Example", "status": "active"},
        {"name": "Two Example", "status": "active"},
    ]}}
    names = [p["name"] for p in pulsed_roster.load(["core"], runner=_runner(teams=teams))]
    assert names == ["One Example", "Two Example"]


def test_members_with_neither_name_nor_handle_are_skipped():
    teams = {"core": {"slug": "core", "members": [{"status": "active", "github_login": "ghost"}]}}
    assert pulsed_roster.load(["core"], runner=_runner(teams=teams)) == []


def test_os_errors_running_pulsed_raise_pulsed_error():
    def run(cmd, **kwargs):
        raise PermissionError("denied")
    with pytest.raises(pulsed_roster.PulsedError, match="cannot run pulsed: denied"):
        pulsed_roster.load(["core"], runner=run)


@pytest.mark.parametrize("payload", ["null", "[]", '{"members": {}}', '{"members": ["x"]}'])
def test_unexpected_json_shapes_raise_pulsed_error(payload):
    def run(cmd, **kwargs):
        return SimpleNamespace(returncode=0, stdout=payload, stderr="")
    with pytest.raises(pulsed_roster.PulsedError, match="unexpected JSON"):
        pulsed_roster.load(["core"], runner=run)
