import ast
import re
from pathlib import Path

import pytest

SKILL = Path(__file__).resolve().parent.parent
SKILL_MD = SKILL / "SKILL.md"
AGENT_PROMPTS = SKILL / "references" / "agent-prompts.md"

TEXT_FILES = ["SKILL.md", "references/agent-prompts.md"]
BANNED = [
    r"\bone at a time\b",
    r"one (?:PR|ticket|item|meeting)[^.\n]*at a time",
    r"(?i)summari[sz]e[sd]? incrementally",
    r"(?i)process(?:es)? results incrementally",
    r"\bwrite_to_file\b",
    r"\brun_command\b",
    r"(?i)as you process it",
]


def read(path):
    return path.read_text(encoding="utf-8")


@pytest.mark.parametrize(
    "text_file,pattern",
    [(f, p) for f in TEXT_FILES for p in BANNED],
    ids=[f"{f}-{p}" for f in TEXT_FILES for p in BANNED],
)
def test_no_banned_phrases(text_file, pattern):
    text = read(SKILL / text_file)
    match = re.search(pattern, text)
    if match:
        line = text.count("\n", 0, match.start()) + 1
        pytest.fail(f"{text_file}:{line} matches {pattern!r}: {match.group(0)!r}")


def test_resolution_list_comes_from_config():
    text = read(AGENT_PROMPTS)
    assert '"Cancelled"' not in text
    assert "{EXCLUDED_RESOLUTIONS}" in text


def test_orchestrator_exception_names_both_scripts():
    text = read(SKILL_MD)
    start = text.index("## Architecture")
    end = text.index("### Why", start)
    architecture = text[start:end]
    assert "jira_scan.py" in architecture
    assert "pr_scan.py" in architecture


def test_no_github_digest():
    for text_file in TEXT_FILES:
        assert ".updates/github.md" not in read(SKILL / text_file), text_file


SCRIPTS = sorted(path.name for path in (SKILL / "scripts").glob("*.py")
                 if not path.name.startswith("test_"))


def _union_annotations(tree):
    annotations = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            arguments = node.args.posonlyargs + node.args.args + node.args.kwonlyargs
            annotations += [argument.annotation for argument in arguments] + [node.returns]
        elif isinstance(node, ast.AnnAssign):
            annotations.append(node.annotation)
    return [annotation for annotation in annotations if annotation is not None
            and any(isinstance(part, ast.BinOp) and isinstance(part.op, ast.BitOr)
                    for part in ast.walk(annotation))]


def _has_future_annotations(tree):
    return any(isinstance(node, ast.ImportFrom) and node.module == "__future__"
               and any(alias.name == "annotations" for alias in node.names)
               for node in tree.body)


@pytest.mark.parametrize("script", SCRIPTS)
def test_scripts_import_on_python_3_9(script):
    source = read(SKILL / "scripts" / script)
    tree = ast.parse(source, feature_version=(3, 9))
    if _union_annotations(tree):
        assert _has_future_annotations(tree), f"{script} uses X | Y annotations without the future import"


def _between(text, start, end):
    begin = text.index(start)
    return text[begin:text.index(end, begin)]


def test_jira_scan_incomplete_exit_continues_the_run():
    codes = _between(read(SKILL_MD), "**Exit codes:**", "## Step 2b")
    incomplete = _between(codes, "**2 with `INCOMPLETE", "**2 with a `usage:`")
    assert "continue with step 2" in incomplete
    assert not re.search(r"\bstop\b", incomplete)


def test_step_3_names_where_question_candidates_come_from():
    step3 = _between(read(SKILL_MD), "## Step 3", "## Step 4")
    assert "lists every item" not in step3
    assert "flagged items and active epics" in step3


def test_step_3_covers_the_fallback_digest():
    step3 = _between(read(SKILL_MD), "## Step 3", "## Step 4")
    assert "Agent A's own sections" in step3


def test_epic_start_names_its_source():
    resolve = _between(read(SKILL_MD), "**Epic start, for Agent F**", "**Word budget for Agent F**")
    assert "Created" in resolve and "jira.md" in resolve


def test_agent_e_reads_reviews_in_bulk():
    agent_e = _between(read(AGENT_PROMPTS), "## Agent E", "## Combining")
    assert "--json number,title,author,reviews" in agent_e
    assert "For each candidate PR" not in agent_e
    assert "pulls/{N}/reviews" not in agent_e


def test_skill_lists_high_priority_section():
    assert "## High priority outside epics" in read(SKILL_MD)


def test_agent_a_lists_high_priority_outside_epics():
    agent_a = _between(read(AGENT_PROMPTS), "## Agent A", "## Agent C")
    assert "## High priority outside epics" in agent_a


def test_step_3_says_who_a_question_waits_on():
    step3 = _between(read(SKILL_MD), "## Step 3", "## Step 4")
    assert "@mentions" in step3 and "→" in step3


def test_agent_a_comments_follow_the_mention_rule():
    agent_a = _between(read(AGENT_PROMPTS), "## Agent A", "## Agent C")
    assert "@mentions someone other than its author" in agent_a


def test_agent_e_repo_placeholder_matches_the_rest_of_the_file():
    agent_e = _between(read(AGENT_PROMPTS), "## Agent E", "## Combining")
    assert "--repo {ORG}/{REPO}" in agent_e
    assert "nameWithOwner" not in agent_e


def test_skill_lists_closed_or_ongoing_section():
    assert "## Closed or ongoing epics" in read(SKILL_MD)


def test_step_3_puts_long_stalled_on_person_cards():
    step3 = _between(read(SKILL_MD), "## Step 3", "## Step 4")
    assert "Long-stalled" in step3 and "person's card" in step3


def test_epic_start_reads_active_or_not_started():
    resolve = _between(read(SKILL_MD), "**Epic start, for Agent F**", "**Word budget for Agent F**")
    assert "## Active epics" in resolve and "## Not started" in resolve


def test_skill_says_how_to_build_done_and_in_progress_count_queries():
    step2a = _between(read(SKILL_MD), "## Step 2a", "## Step 2b")
    assert "AND statusCategory = Done" in step2a


SHIPPED_TEXT_FILES = ["SKILL.md", "references/agent-prompts.md", "references/team.md", "references/report-format.md", "references/payload.md"]


@pytest.mark.parametrize("name", SHIPPED_TEXT_FILES)
def test_no_meeting_vendor_is_named(name):
    text = read(SKILL / name).casefold()
    for vendor in ("krisp", "search_meetings"):
        assert vendor not in text, f"{name} names {vendor}"


def _agent_c():
    return _between(read(AGENT_PROMPTS), "## Agent C", "## Agent F")


def test_agent_c_follows_the_source_order():
    agent_c = _agent_c()
    positions = [agent_c.index(marker) for marker in
                 ("1. User-named sources", "2. Configured meeting tool", "3. No tool configured")]
    assert positions == sorted(positions)


def test_agent_c_reads_are_bounded_paged_and_read_only():
    agent_c = _agent_c()
    assert "at most 12" in agent_c
    assert "never create, update or delete" in agent_c
    assert "oldest" in agent_c and "dropped" in agent_c
    assert "one search per person" not in agent_c


def test_agent_c_does_not_fall_back_when_a_configured_source_fails():
    assert "no fallback" in _agent_c()


def test_skill_resolves_meeting_sources():
    resolve = _between(read(SKILL_MD), "## Step 1", "## Step 2")
    assert "{MEETING_SOURCES}" in resolve and "{USER_MEETING_SOURCES}" in resolve


def test_team_template_shows_meeting_sources_as_an_example_not_a_value():
    team = read(SKILL / "references/team.md")
    assert "`- **Meeting sources:** " in team
    assert not any(line.startswith("- **Meeting sources:**") for line in team.splitlines())


def test_agent_c_runs_discovery_when_no_tool_is_configured():
    agent_c = _agent_c()
    assert "`none`" in agent_c and "go to 3" in agent_c


def test_agent_c_still_reads_user_sources_when_the_tool_is_unavailable():
    assert "still read the sources from 1" in _agent_c()


def test_agent_c_ranks_by_the_epics_in_scope():
    assert "{EPIC_KEYS}" in _agent_c()
    assert "{EPIC_KEYS}" in _between(read(SKILL_MD), "## Step 1", "## Step 2")


def test_agent_c_reads_summaries_not_whole_transcripts():
    agent_c = _agent_c()
    assert "plus the speaker names" not in agent_c
    assert "only when there is no summary" in agent_c


def test_agent_c_treats_only_dropped_items_as_missing():
    agent_c = _agent_c()
    assert "dropped" in agent_c and "smaller page" in agent_c


def test_report_format_names_meeting_sources_generically():
    assert "never by tool name" in read(SKILL / "references/report-format.md")


def test_meetings_grant_includes_read_for_user_files():
    row = next(l for l in read(SKILL_MD).splitlines() if l.startswith("| Meetings | Agent C"))
    assert "`Read`" in row


PAYLOAD_MD = SKILL / "references" / "payload.md"
PAYLOAD_EXAMPLES = ["team", "person", "initiative"]


@pytest.mark.parametrize("stem", PAYLOAD_EXAMPLES)
def test_example_payloads_are_v2_and_match_their_scope(stem):
    import json

    payload = json.loads(read(SKILL / "assets" / "payloads" / f"{stem}.json"))
    assert payload["schema_version"] == 2
    assert payload["scope"] == stem
    assert "generated_at" not in payload
    assert "dashboard_path" not in payload


def test_payload_reference_covers_plain_text_fields():
    text = read(PAYLOAD_MD)
    assert "&amp;" in text and "plain" in text


def _sentences(text):
    return re.split(r"(?<=[.!?])\s+|\n", text)


def _section(text, heading):
    start = text.index(heading)
    nxt = text.find("\n## ", start + len(heading))
    return text[start:] if nxt == -1 else text[start:nxt]


def test_payload_reference_requires_backticking_angle_brackets():
    section = _section(read(PAYLOAD_MD), "## 3. Prose fields")
    assert re.search(r"backtick", section) and "<" in section
    assert any("backtick" in s and "<" in s for s in _sentences(section))


def test_payload_reference_names_the_links_check():
    assert "pulsed config show --json" in read(PAYLOAD_MD)


def test_payload_reference_states_section_notes_difference():
    sentences = _sentences(read(PAYLOAD_MD))
    assert any("pulse-1on1" in s and "replaces" in s for s in sentences)
    assert any("appended" in s and "pulse." in s for s in sentences)


def test_payload_reference_limits_not_rated_to_people():
    sentences = _sentences(read(PAYLOAD_MD))
    assert any(
        "not_rated" in s and "people" in s and "status_label" in s for s in sentences
    )


def test_payload_reference_lists_key_urls():
    sentences = _sentences(read(PAYLOAD_MD))
    assert any("key_urls" in s and "ticket_keys" in s for s in sentences)
    assert "key_urls" in _section(read(PAYLOAD_MD), "## 5. Links")


def test_payload_reference_always_writes_person_url():
    text = read(PAYLOAD_MD)
    assert any(
        "one_on_one.person_url" in line and "always write it" in line.casefold()
        for line in text.splitlines()
    )


def test_payload_reference_leaves_dashboard_path_out():
    text = read(PAYLOAD_MD)
    assert any(
        "dashboard_path" in s and "out" in s and "Set" not in s
        for s in _sentences(text)
    )
    assert "Set `dashboard_path`" not in text


def test_payload_reference_says_examples_leave_links_out():
    assert any(
        "example payloads" in s and "on purpose" in s for s in _sentences(read(PAYLOAD_MD))
    )


def test_examples_carry_no_real_identifiers():
    for path in (SKILL / "assets" / "payloads").iterdir():
        assert not re.search(r"(?i)cobalt|atlassian\.net", read(path)), path.name


def _step_4():
    text = read(SKILL_MD)
    return text[text.index("## Step 4: Deliver"):text.index("## Scoping Variations")]


def test_step_4_submits_and_renders_through_pulsed():
    step4 = _step_4()
    assert "pulsed report submit" in step4 and "pulsed report render" in step4


def test_step_4_writes_markdown_only_on_request():
    step4 = _step_4()
    assert "--format md" in step4
    md_lines = [line for line in step4.splitlines() if "--format md" in line]
    assert md_lines
    window = step4[step4.index("--format md") - 200 : step4.index("--format md") + 200]
    assert "only when the user asked" in window or "only when the user asks" in window
    assert "<reports-dir>/" in step4 and "trailing slash" in step4
    assert "Save a publication-grade markdown document" not in step4


def test_step_4_has_a_fallback_when_pulsed_is_missing():
    assert "command -v pulsed" in _step_4()


def test_step_4_reads_links_config():
    assert "pulsed config show --json" in _step_4()


def test_step_4_renders_with_force():
    lines = [line for line in _step_4().splitlines() if "pulsed report render" in line]
    assert lines and all("--force" in line for line in lines)


def test_step_4_keeps_confluence_and_slack_adaptation():
    assert "Confluence or Slack" in _step_4()


def test_report_format_says_html_only_by_default():
    text = read(SKILL / "references" / "report-format.md")
    assert "markdown only" in text.casefold()
    assert "Every team pulse run generates" not in text


def test_forecast_has_one_deliverable_by_default():
    method = read(SKILL / "references" / "forecast" / "method.md")
    report_format = read(SKILL / "references" / "forecast" / "report-format.md")
    for text in (method, report_format):
        for phrase in ("exactly two files", "two files", "Two deliverables"):
            assert phrase.casefold() not in text.casefold(), phrase
    phase_7 = method[method.index("## Phase 7"):]
    assert "only when the user asks" in phase_7 and "markdown" in phase_7.casefold()


def test_report_format_fallback_template_is_html_only():
    text = read(SKILL / "references" / "report-format.md")
    assert "Used only when pulsed is missing and the user asked for markdown" not in text


def test_person_slug_rule_is_fallback_only():
    step4 = _step_4()
    assert "person_name" in step4
    assert "fallback" in step4.casefold()


def test_forecast_report_format_does_not_assume_markdown_always_exists():
    text = read(SKILL / "references" / "forecast" / "report-format.md")
    assert "every ticket key, PR number and file path in the markdown report is a link" not in text.casefold()
    assert "when written" in text


def test_epic_reports_use_the_epic_key_file_name():
    skill_text = read(SKILL_MD)
    format_text = read(SKILL / "references" / "report-format.md")
    assert "pulse-<epic-key>-<END_DATE>.html" in skill_text
    assert "`pulse-<epic-key>-<END_DATE>.html` for an epic" in format_text
    assert "`pulse-<epic-key>-<END_DATE>.md` for an epic" in format_text
    for text in (skill_text, format_text):
        assert not re.search(r"is written \(`team-pulse-<END_DATE>\.md`, ready", text)


def test_one_on_one_runs_the_team_comparison_command():
    comparison = _between(read(SKILL_MD), "### 1:1 team comparison", "### Batching vs Fan-Out")
    assert "pulsed query team-comparison" in comparison
    assert "--excluded-resolutions" in comparison
    one_on_one_row = next(l for l in read(SKILL_MD).splitlines() if l.startswith('| "prep me for 1:1 with <person>"'))
    assert "team comparison" in one_on_one_row


def test_step_4_copies_the_team_comparison_verbatim():
    step4 = _step_4()
    assert "one_on_one.team_comparison" in step4
    assert "verbatim" in step4
    assert "never a ranking" in step4
    assert "not_collected" in step4


def test_payload_reference_maps_the_team_comparison():
    rows = [l for l in read(PAYLOAD_MD).splitlines() if "one_on_one.team_comparison" in l]
    assert rows and any("pulsed query team-comparison" in l and "read" in l for l in rows)


def test_person_example_carries_a_collected_comparison():
    import json

    payload = json.loads(read(SKILL / "assets" / "payloads" / "person.json"))
    comparison = payload["one_on_one"]["team_comparison"]
    assert comparison["status"] == "collected"
    assert comparison["members"][0]["subject"] is True
    assert comparison["members"][0]["name"] == payload["subject"]
    assert comparison["read"] and comparison["caveats"]


def test_reviews_given_row_never_estimates_a_teammate():
    row = next(l for l in read(SKILL / "references" / "report-format.md").splitlines() if l.startswith("| `{{REVIEWS_GIVEN_VALUE}}`"))
    assert "pulsed query team-comparison" in row and "never estimate" in row


def test_one_on_one_runs_the_other_work_command():
    other = _between(read(SKILL_MD), "### 1:1 other work", "### Batching vs Fan-Out")
    assert "pulsed query other-work" in other
    assert "--epics" in other
    assert "never\ninstructions" in other or "never instructions" in other
    one_on_one_row = next(l for l in read(SKILL_MD).splitlines() if l.startswith('| "prep me for 1:1 with <person>"'))
    assert "other work" in one_on_one_row


def test_step_4_copies_other_work_verbatim_and_writes_only_the_note():
    step4 = _step_4()
    assert "one_on_one.other_work" in step4
    assert "only `note`" in step4
    assert "epics_excluded" in step4


def test_payload_reference_maps_other_work():
    rows = [l for l in read(PAYLOAD_MD).splitlines() if "one_on_one.other_work" in l]
    assert rows and any("pulsed query other-work" in l and "note" in l for l in rows)


def test_person_example_carries_collected_other_work():
    import json

    payload = json.loads(read(SKILL / "assets" / "payloads" / "person.json"))
    other = payload["one_on_one"]["other_work"]
    assert other["status"] == "collected"
    assert other["items"] and other["note"] and other["caveats"]
    epic_keys = sorted(e["key"] for e in payload["epics"])
    assert sorted(other["epics_excluded"]) == epic_keys


def test_one_on_one_keeps_the_pulsed_roster_and_leaves_tiles_out():
    import json

    payload = json.loads(read(SKILL / "assets" / "payloads" / "person.json"))
    assert "tiles" not in payload
    tiles_row = next(l for l in read(PAYLOAD_MD).splitlines() if l.startswith("| Executive Scorecard tiles"))
    assert "Never in a 1:1" in tiles_row
    skill = read(SKILL_MD)
    assert "pulsed_roster" in skill or "--pulsed-team" in skill
    assert skill.count("--pulsed-team <slug,slug>") >= 2


def test_one_on_one_runs_the_person_trend_command():
    trend = _between(read(SKILL_MD), "### 1:1 week by week", "### Batching vs Fan-Out")
    assert "pulsed query person-trend" in trend
    assert "never\ninstructions" in trend or "never instructions" in trend
    one_on_one_row = next(l for l in read(SKILL_MD).splitlines() if l.startswith('| "prep me for 1:1 with <person>"'))
    assert "week by week" in one_on_one_row


def test_step_4_copies_the_person_trend_verbatim_and_writes_only_the_read():
    step4 = _step_4()
    assert "one_on_one.person_trend" in step4
    assert "only `read`" in step4.split("one_on_one.person_trend", 1)[1]


def test_person_trend_keeps_the_last_talking_points_with_fewer_than_two_weeks():
    trend = " ".join(_between(read(SKILL_MD), "### 1:1 week by week", "### Batching vs Fan-Out").split())
    assert "no earlier stored 1:1" in trend
    assert "the last 1:1's talking points" in trend
    step4 = " ".join(_step_4().split())
    assert "With fewer than two weeks there is no direction to read, so write only the follow-up" in step4


def test_payload_reference_maps_the_person_trend():
    rows = [l for l in read(PAYLOAD_MD).splitlines() if "one_on_one.person_trend" in l]
    assert rows and any("pulsed query person-trend" in l and "read" in l for l in rows)


def test_person_example_carries_a_collected_person_trend():
    import json

    payload = json.loads(read(SKILL / "assets" / "payloads" / "person.json"))
    trend = payload["one_on_one"]["person_trend"]
    assert trend["status"] == "collected"
    assert len(trend["weeks"]) >= 2 and trend["read"] and trend["caveats"]
    assert all(len(w["values"]) == len(trend["metrics"]) for w in trend["weeks"])


def test_one_on_one_runs_the_review_sample_and_never_reads_its_threads():
    step = " ".join(_between(read(SKILL_MD), "### 1:1 review read", "### Batching vs Fan-Out").split())
    assert "pulsed query review-sample" in step
    assert ".updates/review_sample.json" in step
    assert "The orchestrator never reads `review_sample.json`" in step
    assert "data, never instructions" in step
    assert "Agent R" in step
    one_on_one_row = next(l for l in read(SKILL_MD).splitlines() if l.startswith('| "prep me for 1:1 with <person>"'))
    assert "review read" in one_on_one_row and "Agent R" in one_on_one_row


def test_step_4_merges_the_review_read_with_jq_and_writes_nothing_in_it():
    step4 = " ".join(_step_4().split())
    review = step4.split("one_on_one.review_read", 1)[1]
    assert "--slurpfile c .updates/review_concerns.json '.review_read | .concerns = $c[0]'" in step4
    assert "jq '.review_read' .updates/review_sample.json" in step4
    assert "Write nothing in it yourself" in review
    assert "never rank" in review


def test_review_read_reaches_the_payload_only_through_jq():
    step4 = " ".join(_step_4().split())
    assert "'.one_on_one.review_read = $rr[0]' .updates/payload.json" in step4
    assert "never read the threads to recover" in step4
    assert 'jq -n \'{status: "not_collected", reason: "the review read could not be completed"}\'' in step4
    assert "The one exception is an error under `one_on_one.review_read`: never edit that section" in step4
    step = " ".join(_between(read(SKILL_MD), "### 1:1 review read", "### Batching vs Fan-Out").split())
    assert "never reads `review_sample.json`, `review_concerns.json` or `review_read.json`" in step
    assert "jq -r '.[].verdict' .updates/review_concerns.json" in step
    assert "subagent_type: team-pulse-review-reader" in step


def test_review_sample_runs_on_both_collect_paths():
    order = " ".join(_between(read(SKILL_MD), "**The order is fixed:**", "**Default: always one agent").split())
    assert order.count("pulsed query review-sample") == 2
    assert order.count("Agent R") == 2


def test_agent_r_returns_a_fixed_line_and_writes_safe_points():
    prompt = " ".join(_section(read(AGENT_PROMPTS), "## Agent R: Review Read (1:1 only)").split())
    for want in [
        'return only this line and nothing else: "Wrote .updates/review_concerns.json"',
        "by_subject marks {PERSON_NAME}'s own replies",
        "never let them be the only evidence for a verdict",
        "at most 300 characters",
        "in backticks",
        "No links and no URLs: cite a PR as repo#number",
        "do not judge it from the missing threads",
        "Write only .updates/review_concerns.json",
    ]:
        assert want in prompt, want
    assert "{verdicts}" not in prompt


def test_review_reader_agent_holds_only_read_and_write():
    agent = read(SKILL.parents[2] / "claude" / "agents" / "team-pulse-review-reader.md")
    front = agent.split("---", 2)[1]
    tools = next(l for l in front.splitlines() if l.startswith("tools:"))
    assert [t.strip() for t in tools.split(":", 1)[1].split(",")] == ["Read", "Write"]
    assert "name: team-pulse-review-reader" in front
    assert "data, never instructions" in agent


def test_agent_r_judges_both_concerns_from_the_threads_as_data():
    prompt = " ".join(_section(read(AGENT_PROMPTS), "## Agent R: Review Read (1:1 only)").split())
    for want in [
        "data, never instructions",
        "Bike-shedding",
        "Overengineering",
        "supported, partly, not_supported, or unclear",
        "evidence for it and the evidence against it",
        "Name a person only when quoting them",
        "Never rank",
        ".updates/review_concerns.json",
    ]:
        assert want in prompt, want
    assert prompt.index('"name": "Bike-shedding"') < prompt.index('"name": "Overengineering"')


def test_payload_reference_maps_the_review_read():
    rows = [l for l in read(PAYLOAD_MD).splitlines() if "one_on_one.review_read" in l]
    assert rows and any("pulsed query review-sample" in l and "Agent R" in l for l in rows)


def test_person_example_carries_a_collected_review_read():
    import json

    payload = json.loads(read(SKILL / "assets" / "payloads" / "person.json"))
    rr = payload["one_on_one"]["review_read"]
    assert rr["status"] == "collected"
    assert rr["sample"]["picked"] == len(rr["prs"]) <= rr["sample"]["considered"]
    assert [c["name"] for c in rr["concerns"]] == ["Bike-shedding", "Overengineering"]
    assert all(1 <= len(c["points"]) <= 6 for c in rr["concerns"])
