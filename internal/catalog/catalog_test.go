package catalog

import (
	"io/fs"
	"os"
	"path"
	"regexp"
	"strings"
	"testing"
)

func TestLoadEmbeddedCatalog(t *testing.T) {
	t.Parallel()
	cat, err := Load(FS)
	if err != nil {
		t.Fatalf("Load(FS) failed: %v", err)
	}
	if cat.Version != "4.0.0" {
		t.Errorf("Version = %q, want 4.0.0", cat.Version)
	}
	wantTracks := []string{"opinionated", "basics", "product", "copy-polish", "custom"}
	if len(cat.Tracks) != len(wantTracks) {
		t.Fatalf("len(Tracks) = %d, want %d", len(cat.Tracks), len(wantTracks))
	}
	for i, id := range wantTracks {
		if cat.Tracks[i].ID != id {
			t.Errorf("Tracks[%d].ID = %q, want %q", i, cat.Tracks[i].ID, id)
		}
	}
	if cat.Explainers.RepoOverview == "" || len(cat.Explainers.Concepts) < 4 {
		t.Errorf("Explainers incomplete: %+v", cat.Explainers)
	}
}

func TestLoadFromDirFS(t *testing.T) {
	t.Parallel()
	cat, err := Load(os.DirFS("."))
	if err != nil {
		t.Fatalf("Load(os.DirFS(.)) failed: %v", err)
	}
	if len(cat.Skills) != 55 {
		t.Errorf("expected exactly 55 skills in catalog, got %d", len(cat.Skills))
	}
}

func TestPrunedSkillsAndCommandsAbsent(t *testing.T) {
	t.Parallel()
	cat, err := Load(FS)
	if err != nil {
		t.Fatal(err)
	}

	retiredSkills := []string{
		"to-spec",
		"to-tickets",
		"implement",
		"domain-modeling",
		"grill-with-docs",
		"architecture-decision-records",
		"javascript-testing-patterns",
		"improve-codebase-architecture",
		"codebase-design",
	}

	for _, name := range retiredSkills {
		if _, ok := cat.SkillMeta(name); ok {
			t.Errorf("retired skill %q still present in tracks.yaml skills metadata", name)
		}
		if _, err := FS.Open(path.Join("shared/skills", name)); err == nil {
			t.Errorf("retired skill directory shared/skills/%s still exists", name)
		}
		if _, err := FS.Open(path.Join("antigravity/skills", name)); err == nil {
			t.Errorf("retired skill directory antigravity/skills/%s still exists", name)
		}
		for _, tr := range cat.Tracks {
			for _, s := range tr.Skills {
				if s == name {
					t.Errorf("track %q still references retired skill %q", tr.ID, name)
				}
			}
			for _, s := range tr.AntigravitySkills {
				if s == name {
					t.Errorf("track %q antigravity_skills still references retired skill %q", tr.ID, name)
				}
			}
		}
	}

	if _, mapped := commandToSkill["to-tickets.md"]; mapped {
		t.Errorf("commandToSkill still maps retired command to-tickets.md")
	}
	for _, cmdPath := range []string{"claude/commands/to-tickets.md", "opencode/commands/to-tickets.md"} {
		if _, err := FS.Open(cmdPath); err == nil {
			t.Errorf("retired command file %s still exists", cmdPath)
		}
	}

	staleRefRe := regexp.MustCompile(`\.\./(to-spec|to-tickets|implement|domain-modeling|grill-with-docs|architecture-decision-records|javascript-testing-patterns|improve-codebase-architecture|codebase-design)/|/(to-spec|to-tickets|domain-modeling|grill-with-docs|architecture-decision-records|javascript-testing-patterns|improve-codebase-architecture|codebase-design)\b|` + "`/implement`")
	_ = fs.WalkDir(FS, ".", func(p string, d fs.DirEntry, wErr error) error {
		if wErr != nil || d.IsDir() || !strings.HasSuffix(p, ".md") {
			return nil
		}
		b, err := fs.ReadFile(FS, p)
		if err != nil {
			t.Fatalf("reading %s: %v", p, err)
		}
		if match := staleRefRe.FindString(string(b)); match != "" {
			t.Errorf("catalog markdown %s still contains retired reference %q", p, match)
		}
		return nil
	})
}

func TestCommandToSkillBidirectionalParity(t *testing.T) {
	t.Parallel()
	cat, err := Load(FS)
	if err != nil {
		t.Fatal(err)
	}

	for cmdFile, skillName := range commandToSkill {
		if _, ok := cat.SkillMeta(skillName); !ok {
			t.Errorf("commandToSkill[%q] = %q, which is missing from catalog SkillMeta", cmdFile, skillName)
		}
		for _, harness := range []string{HarnessClaude, HarnessOpenCode} {
			p := path.Join(harness, "commands", cmdFile)
			if _, err := FS.Open(p); err != nil {
				t.Errorf("commandToSkill key %q missing file %s: %v", cmdFile, p, err)
			}
		}
	}

	for _, harness := range []string{HarnessClaude, HarnessOpenCode} {
		entries, err := FS.ReadDir(path.Join(harness, "commands"))
		if err != nil {
			t.Fatalf("ReadDir(%s/commands): %v", harness, err)
		}
		for _, entry := range entries {
			if entry.IsDir() || !strings.HasSuffix(entry.Name(), ".md") {
				continue
			}
			if _, ok := commandToSkill[entry.Name()]; !ok {
				t.Errorf("%s/commands/%s is not mapped in commandToSkill", harness, entry.Name())
			}
		}
	}
}

func TestSupportedHarnessesAndBatonPassExclusivity(t *testing.T) {
	t.Parallel()
	cat, err := Load(FS)
	if err != nil {
		t.Fatal(err)
	}

	for _, h := range SupportedHarnesses() {
		if !IsSupportedHarness(h) {
			t.Errorf("expected %q to be supported", h)
		}
		skills, err := cat.TrackSkills("opinionated", h)
		if err != nil {
			t.Fatalf("TrackSkills(opinionated, %s) failed: %v", h, err)
		}
		hasBaton := false
		hasOrch := false
		hasSwarm := false
		hasStartSmall := false
		hasUpdater := false
		for _, s := range skills {
			switch s {
			case "baton-pass":
				hasBaton = true
			case "antigravity-orchestration":
				hasOrch = true
			case "peer-pipeline-swarm":
				hasSwarm = true
			case "start-small":
				hasStartSmall = true
			case "plugin-updater":
				hasUpdater = true
			}
		}
		if !hasUpdater {
			t.Errorf("harness %s opinionated track missing plugin-updater", h)
		}
		if h == HarnessAntigravity {
			if !hasBaton || !hasOrch || !hasSwarm || !hasStartSmall {
				t.Errorf("antigravity opinionated track missing exclusive skills: baton=%v orch=%v swarm=%v start-small=%v", hasBaton, hasOrch, hasSwarm, hasStartSmall)
			}
		} else {
			if hasBaton || hasOrch || hasSwarm || hasStartSmall {
				t.Errorf("harness %s leaked antigravity-only skill: baton=%v orch=%v swarm=%v start-small=%v", h, hasBaton, hasOrch, hasSwarm, hasStartSmall)
			}
		}
	}

	for _, unsupported := range []string{"copilot", "cursor", "vscode", "claude-desktop", "gemini"} {
		if IsSupportedHarness(unsupported) {
			t.Errorf("expected %q to be unsupported in v4", unsupported)
		}
	}
}

func TestEveryCatalogSkillDirectoryHasCompleteMetadata(t *testing.T) {
	t.Parallel()
	cat, err := Load(FS)
	if err != nil {
		t.Fatal(err)
	}

	sharedEntries, err := FS.ReadDir("shared/skills")
	if err != nil {
		t.Fatal(err)
	}
	for _, entry := range sharedEntries {
		if !entry.IsDir() || strings.HasPrefix(entry.Name(), "codebase-memory-") {
			continue
		}
		if entry.Name() == "baton-pass" || entry.Name() == "antigravity-orchestration" || entry.Name() == "peer-pipeline-swarm" || entry.Name() == "start-small" {
			t.Errorf("antigravity-only skill %q must not exist in shared/skills", entry.Name())
		}
		meta, ok := cat.SkillMeta(entry.Name())
		if !ok {
			t.Errorf("shared skill %q missing from tracks.yaml skills metadata", entry.Name())
			continue
		}
		if meta.Category == "" || meta.SlashCommand == "" || meta.Short == "" || meta.Long == "" || meta.StarterPrompt == "" {
			t.Errorf("shared skill %q has incomplete metadata: %+v", entry.Name(), meta)
		}
	}

	agyEntries, err := FS.ReadDir("antigravity/skills")
	if err != nil {
		t.Fatal(err)
	}
	for _, entry := range agyEntries {
		if !entry.IsDir() {
			continue
		}
		meta, ok := cat.SkillMeta(entry.Name())
		if !ok {
			t.Errorf("antigravity skill %q missing from tracks.yaml skills metadata", entry.Name())
			continue
		}
		if meta.Short == "" || meta.Long == "" {
			t.Errorf("antigravity skill %q missing short/long descriptions", entry.Name())
		}
	}
}

func TestTrackCrossReferenceClosure_C4(t *testing.T) {
	t.Parallel()
	cat, err := Load(FS)
	if err != nil {
		t.Fatal(err)
	}

	refRe := regexp.MustCompile(`\.\./([a-z0-9-]+)/SKILL\.md`)

	for _, trackID := range []string{"opinionated", "basics", "product", "copy-polish"} {
		for _, harness := range SupportedHarnesses() {
			skills, err := cat.TrackSkills(trackID, harness)
			if err != nil {
				t.Fatalf("TrackSkills(%s, %s) error: %v", trackID, harness, err)
			}
			inTrack := make(map[string]bool, len(skills))
			for _, s := range skills {
				inTrack[s] = true
			}

			for _, skillName := range skills {
				skillPath := path.Join("shared/skills", skillName, "SKILL.md")
				if harness == HarnessAntigravity {
					overridePath := path.Join("antigravity/skills", skillName, "SKILL.md")
					if _, err := FS.Open(overridePath); err == nil {
						skillPath = overridePath
					}
				}
				data, err := FS.ReadFile(skillPath)
				if err != nil {
					t.Fatalf("reading %s for (%s, %s): %v", skillPath, trackID, harness, err)
				}
				for _, line := range strings.Split(string(data), "\n") {
					matches := refRe.FindAllStringSubmatch(line, -1)
					for _, m := range matches {
						targetSkill := m[1]
						lowerLine := strings.ToLower(line)
						isGuardedOptional := strings.Contains(lowerLine, "when installed") || strings.Contains(lowerLine, "if installed") || strings.Contains(lowerLine, "optional")
						if !inTrack[targetSkill] && (trackID == "opinionated" || trackID == "product" || !isGuardedOptional) {
							t.Errorf("track %q on harness %q includes skill %q (%s) which references ../%s/SKILL.md without optional guard or inclusion",
								trackID, harness, skillName, skillPath, targetSkill)
						}
					}
				}
			}
		}
	}
}

func TestHarnessTemplatesDistinctAndBatonFreeOutsideAntigravity(t *testing.T) {
	t.Parallel()
	cat, err := Load(FS)
	if err != nil {
		t.Fatal(err)
	}

	seenGlobal := make(map[string]string)
	seenProject := make(map[string]string)

	for _, h := range SupportedHarnesses() {
		for _, light := range []bool{false, true} {
			gBytes, err := cat.GlobalConfigTemplate(h, light)
			if err != nil {
				t.Fatalf("GlobalConfigTemplate(%s, light=%v) error: %v", h, light, err)
			}
			gStr := string(gBytes)
			if len(strings.TrimSpace(gStr)) == 0 {
				t.Fatalf("GlobalConfigTemplate(%s, light=%v) is empty", h, light)
			}
			if h != HarnessAntigravity {
				if strings.Contains(gStr, "baton-pass") || strings.Contains(gStr, "autonomous-circuit-breaker") || strings.Contains(gStr, "start-small") {
					t.Errorf("GlobalConfigTemplate(%s, light=%v) leaked baton-pass, circuit-breaker, or start-small", h, light)
				}
			}
			if !light {
				for prevH, prevContent := range seenGlobal {
					if prevContent == gStr {
						t.Errorf("GlobalConfigTemplate(%s) is identical to %s", h, prevH)
					}
				}
				seenGlobal[h] = gStr
			}
		}

		pBytes, err := cat.ProjectConfigTemplate(h)
		if err != nil {
			t.Fatalf("ProjectConfigTemplate(%s) error: %v", h, err)
		}
		pStr := string(pBytes)
		if !strings.Contains(pStr, "{{PROJECT_NAME}}") || !strings.Contains(pStr, "<!-- LANGUAGE_SPECIFIC -->") {
			t.Errorf("ProjectConfigTemplate(%s) missing placeholders", h)
		}
		if h != HarnessAntigravity {
			if strings.Contains(pStr, "baton-pass") || strings.Contains(pStr, "autonomous-circuit-breaker") || strings.Contains(pStr, "start-small") {
				t.Errorf("ProjectConfigTemplate(%s) leaked baton-pass, circuit-breaker, or start-small", h)
			}
		}
		for prevH, prevContent := range seenProject {
			if prevContent == pStr {
				t.Errorf("ProjectConfigTemplate(%s) is identical to %s", h, prevH)
			}
		}
		seenProject[h] = pStr
	}
}

func TestCommandsForSkillsFiltering(t *testing.T) {
	t.Parallel()
	cat, err := Load(FS)
	if err != nil {
		t.Fatal(err)
	}

	copySkills, err := cat.TrackSkills("copy-polish", HarnessClaude)
	if err != nil {
		t.Fatal(err)
	}
	cmds := cat.CommandsForSkills(HarnessClaude, copySkills)
	hasCopyEdit := false
	hasPluginUpdate := false
	hasStart := false
	for _, c := range cmds {
		switch c {
		case "copy-edit.md":
			hasCopyEdit = true
		case "plugin-update.md":
			hasPluginUpdate = true
		case "start.md":
			hasStart = true
		}
	}
	if !hasCopyEdit || !hasPluginUpdate {
		t.Errorf("expected copy-edit.md and plugin-update.md in copy-polish commands, got %v", cmds)
	}
	if hasStart {
		t.Errorf("did not expect start.md in copy-polish commands, got %v", cmds)
	}

	emptyCmds := cat.CommandsForSkills(HarnessClaude, []string{})
	if len(emptyCmds) != 1 || emptyCmds[0] != "plugin-update.md" {
		t.Errorf("expected explicit empty slice []string{} to return only [plugin-update.md], got %v", emptyCmds)
	}
	nilCmds := cat.CommandsForSkills(HarnessClaude, nil)
	if len(nilCmds) <= 1 {
		t.Errorf("expected nil installedSkills to preserve wildcard subdir commands, got %v", nilCmds)
	}
}

func TestAntigravityDualModeBatonPassCatalogInvariants(t *testing.T) {
	t.Parallel()

	hooksBytes, err := fs.ReadFile(FS, "antigravity/hooks.json")
	if err != nil {
		t.Fatalf("reading antigravity/hooks.json: %v", err)
	}
	hooksStr := string(hooksBytes)
	for _, matcher := range []string{`"swarm"`, `"read_board"`, `"post_message"`, `"swarm_wait"`} {
		if !strings.Contains(hooksStr, matcher) {
			t.Errorf("antigravity/hooks.json missing matcher %s", matcher)
		}
	}

	batonSkillBytes, err := fs.ReadFile(FS, "antigravity/skills/baton-pass/SKILL.md")
	if err != nil {
		t.Fatalf("reading baton-pass/SKILL.md: %v", err)
	}
	batonTemplateBytes, err := fs.ReadFile(FS, "antigravity/skills/baton-pass/references/template.md")
	if err != nil {
		t.Fatalf("reading baton-pass/references/template.md: %v", err)
	}
	batonSkill := string(batonSkillBytes)
	batonTemplate := string(batonTemplateBytes)

	sharedHeadings := []string{
		"Execution Mode:",
		"## 1. Active Files & Contracts",
		"## 2. Decisions, Evidence & Test Results",
		"## 3. Pending Steps (Ordered)",
		"## 4. Negative Constraints (Do Not Repeat)",
	}
	for _, heading := range sharedHeadings {
		if !strings.Contains(batonSkill, heading) {
			t.Errorf("baton-pass/SKILL.md missing aligned heading/field %q", heading)
		}
		if !strings.Contains(batonTemplate, heading) {
			t.Errorf("baton-pass/references/template.md missing aligned heading/field %q", heading)
		}
	}
	for _, needle := range []string{
		"Without Swarm",
		"With Swarm",
		"status --porcelain",
		"wip: baton snapshot",
		"Ingest ~/.gemini/handoffs/<project-key>/<YYYY-MM-DD-HHMMSS>-<slug>-ACTIVE_CONTEXT.md and continue from Pending Steps.",
	} {
		if !strings.Contains(batonSkill, needle) {
			t.Errorf("baton-pass/SKILL.md missing required dual-mode content %q", needle)
		}
	}

	swarmSkillBytes, err := fs.ReadFile(FS, "antigravity/skills/peer-pipeline-swarm/SKILL.md")
	if err != nil {
		t.Fatalf("reading peer-pipeline-swarm/SKILL.md: %v", err)
	}
	swarmSkill := string(swarmSkillBytes)
	for _, needle := range []string{
		"### 5. Baton-Pass Mid-Swarm or Between Phases",
		"git rev-parse --verify",
		"status --porcelain",
		"wip: baton snapshot",
		"@coordinator [blocked] context-cap",
	} {
		if !strings.Contains(swarmSkill, needle) {
			t.Errorf("peer-pipeline-swarm/SKILL.md missing %q", needle)
		}
	}

	orchBytes, err := fs.ReadFile(FS, "antigravity/skills/antigravity-orchestration/SKILL.md")
	if err != nil {
		t.Fatalf("reading antigravity-orchestration/SKILL.md: %v", err)
	}
	orchStr := string(orchBytes)
	if strings.Contains(orchStr, "bytes since last compaction") {
		t.Errorf("antigravity-orchestration/SKILL.md still contains stale bytes-only BATON formula")
	}
	if !strings.Contains(orchStr, "input_tokens") {
		t.Errorf("antigravity-orchestration/SKILL.md missing API telemetry BATON formula")
	}

	readmeBytes, err := fs.ReadFile(FS, "antigravity/README.md")
	if err != nil {
		t.Fatalf("reading antigravity/README.md: %v", err)
	}
	readmeStr := string(readmeBytes)
	if !strings.Contains(readmeStr, "21 tools") {
		t.Errorf("antigravity/README.md missing '21 tools' registration count")
	}
	if strings.Contains(readmeStr, "transcript bytes since the last compaction") {
		t.Errorf("antigravity/README.md still contains stale bytes-only BATON description")
	}
}

func TestAntigravityCarbonMediumDefaultAndStartSmallCatalogInvariants(t *testing.T) {
	t.Parallel()

	if !IsAntigravityOnlySkill("start-small") {
		t.Errorf("expected IsAntigravityOnlySkill(\"start-small\") to be true")
	}

	cat, err := Load(FS)
	if err != nil {
		t.Fatalf("Load(FS) failed: %v", err)
	}
	meta, ok := cat.SkillMeta("start-small")
	if !ok {
		t.Fatalf("expected start-small in catalog SkillMeta")
	}
	if !meta.AntigravityOnly || meta.SlashCommand != "/start-small" || meta.Category == "" || meta.Short == "" || meta.Long == "" || meta.StarterPrompt == "" {
		t.Errorf("start-small metadata incomplete or not antigravity_only: %+v", meta)
	}
	for _, h := range []string{HarnessClaude, HarnessZed, HarnessOpenCode} {
		for _, sm := range cat.SkillsForHarness(h) {
			if sm.Name == "start-small" {
				t.Errorf("SkillsForHarness(%s) leaked antigravity-only start-small", h)
			}
		}
	}

	startSmallBytes, err := fs.ReadFile(FS, "antigravity/skills/start-small/SKILL.md")
	if err != nil {
		t.Fatalf("reading antigravity/skills/start-small/SKILL.md: %v", err)
	}
	startSmallStr := string(startSmallBytes)
	for _, needle := range []string{"gemini-helium-xhigh", "gemini-helium-low", "gemini-4-neon-xhigh"} {
		if !strings.Contains(startSmallStr, needle) {
			t.Errorf("antigravity/skills/start-small/SKILL.md missing %q", needle)
		}
	}

	for _, cfgPath := range []string{"antigravity/GEMINI.md", "antigravity/templates/GEMINI-BASE.md"} {
		cfgBytes, rErr := fs.ReadFile(FS, cfgPath)
		if rErr != nil {
			t.Fatalf("reading %s: %v", cfgPath, rErr)
		}
		cfgStr := string(cfgBytes)
		for _, needle := range []string{"Neon High", "gemini-4-neon-high", "gemini-4-neon-xhigh", "gemini-helium-xhigh", "gemini-helium-high", "gemini-helium-low", "/start-small"} {
			if !strings.Contains(cfgStr, needle) {
				t.Errorf("%s missing %q", cfgPath, needle)
			}
		}
	}

	checkNoInvalidModelIDs := func(p string) {
		b, rErr := fs.ReadFile(FS, p)
		if rErr != nil {
			t.Fatalf("reading %s: %v", p, rErr)
		}
		s := string(b)
		for _, bad := range []string{"gemini-4-helium-", "gemini-4-neon-medium"} {
			if strings.Contains(s, bad) {
				t.Errorf("%s contains invalid or retired model ID %q", p, bad)
			}
		}
	}
	if wErr := fs.WalkDir(FS, "antigravity", func(p string, d fs.DirEntry, err error) error {
		if err != nil {
			return err
		}
		if d.IsDir() || !strings.HasSuffix(p, ".md") {
			return nil
		}
		checkNoInvalidModelIDs(p)
		return nil
	}); wErr != nil {
		t.Fatalf("walking antigravity FS: %v", wErr)
	}
	checkNoInvalidModelIDs("tracks.yaml")
}

func TestAntigravityThinSupervisorPlannerAndManifestCatalogInvariants(t *testing.T) {
	t.Parallel()

	pluginBytes, err := fs.ReadFile(FS, "antigravity/plugins/antigravity-subagents/plugin.json")
	if err != nil {
		t.Fatalf("reading plugin.json: %v", err)
	}
	pluginStr := string(pluginBytes)
	for _, needle := range []string{`"version": "1.3.0"`, "planner"} {
		if !strings.Contains(pluginStr, needle) {
			t.Errorf("plugin.json missing %q", needle)
		}
	}

	plannerFM, plannerBody := parseAgentFrontmatter(t, "antigravity/plugins/antigravity-subagents/agents/planner.md")
	if plannerFM["name"] != "planner" || plannerFM["subagent"] != "true" || plannerFM["mainAgent"] != "false" {
		t.Errorf("unexpected planner.md frontmatter: %+v", plannerFM)
	}
	if _, hasModel := plannerFM["model"]; hasModel {
		t.Errorf("planner.md must not set frontmatter model:")
	}
	if _, hasEffort := plannerFM["effort"]; hasEffort {
		t.Errorf("planner.md must not set frontmatter effort:")
	}
	if plannerFM["tools"] != "[read_file, write_file, edit_file, run_command]" {
		t.Errorf("planner.md tools = %q, want [read_file, write_file, edit_file, run_command]", plannerFM["tools"])
	}
	for _, needle := range []string{
		"Open Questions for User",
		"docs/plans/",
		"/tmp/plan-",
		"build_subagent_context.py pre-code",
		"TURN1_READ_MANIFEST",
	} {
		if !strings.Contains(plannerBody, needle) {
			t.Errorf("planner.md missing %q", needle)
		}
	}

	for _, implPath := range []string{
		"antigravity/plugins/antigravity-subagents/agents/implementer.md",
		"claude/agents/implementer.md",
		"opencode/agents/implementer.md",
		"shared/skills/subagent-driven-development/SKILL.md",
		"shared/skills/subagent-driven-development/implementer-prompt.md",
	} {
		b, rErr := fs.ReadFile(FS, implPath)
		if rErr != nil {
			t.Fatalf("reading %s: %v", implPath, rErr)
		}
		if !strings.Contains(string(b), "Turn-1 Parallel Read Manifest") {
			t.Errorf("%s missing Turn-1 Parallel Read Manifest instruction", implPath)
		}
	}

	bundlerBytes, err := fs.ReadFile(FS, "shared/skills/subagent-driven-development/scripts/build_subagent_context.py")
	if err != nil {
		t.Fatalf("reading build_subagent_context.py: %v", err)
	}
	for _, needle := range []string{
		"Turn-1 Parallel Read Manifest",
		"TURN1_READ_MANIFEST:",
		"--touch",
		"--skills-dir",
	} {
		if !strings.Contains(string(bundlerBytes), needle) {
			t.Errorf("build_subagent_context.py missing %q", needle)
		}
	}

	for _, cfgPath := range []string{
		"antigravity/GEMINI.md",
		"antigravity/templates/GEMINI-BASE.md",
		"antigravity/skills/start/SKILL.md",
		"antigravity/skills/start-small/SKILL.md",
		"antigravity/skills/lifecycle/SKILL.md",
		"antigravity/skills/peer-pipeline-swarm/SKILL.md",
		"antigravity/skills/antigravity-orchestration/SKILL.md",
		"antigravity/skills/future-model-router/SKILL.md",
	} {
		b, rErr := fs.ReadFile(FS, cfgPath)
		if rErr != nil {
			t.Fatalf("reading %s: %v", cfgPath, rErr)
		}
		s := string(b)
		for _, needle := range []string{"planner", "120k"} {
			if !strings.Contains(s, needle) {
				t.Errorf("%s missing %q", cfgPath, needle)
			}
		}
	}

	breakerBytes, err := fs.ReadFile(FS, "antigravity/hooks/autonomous_breaker.py")
	if err != nil {
		t.Fatalf("reading autonomous_breaker.py: %v", err)
	}
	breakerStr := string(breakerBytes)
	for _, needle := range []string{
		`"BATON_BLOCK_TOKENS", 350000`,
		`"BATON_WARN_TOKENS", 310000`,
		`"BATON_HARD_CEILING_TOKENS", 450000`,
		`"SUBAGENT_TOKEN_CAP", 350000`,
		`BATON_CONTINUE:`,
		`swarm(action=\"add\", name=\"orch-next\", model=\"gemini-4-neon-high\", workspace=\"inherit\")`,
	} {
		if !strings.Contains(breakerStr, needle) {
			t.Errorf("autonomous_breaker.py missing %q", needle)
		}
	}

	for _, childOrchPath := range []string{
		"antigravity/GEMINI.md",
		"antigravity/templates/GEMINI-BASE.md",
		"antigravity/skills/baton-pass/SKILL.md",
		"antigravity/skills/start/SKILL.md",
		"antigravity/skills/start-small/SKILL.md",
		"antigravity/skills/antigravity-orchestration/SKILL.md",
	} {
		b, rErr := fs.ReadFile(FS, childOrchPath)
		if rErr != nil {
			t.Fatalf("reading %s: %v", childOrchPath, rErr)
		}
		s := string(b)
		for _, needle := range []string{"Child Orchestrator", "BATON_CONTINUE"} {
			if !strings.Contains(s, needle) {
				t.Errorf("%s missing %q", childOrchPath, needle)
			}
		}
	}

	staleThresholds := []string{
		"256k",
		"205k",
		"235k",
		"SUBAGENT_TOKEN_CAP=200000",
		"200k hard cap",
		"`200k` hard cap",
		"200k SUBAGENT_TOKEN_CAP",
		"`200k` `SUBAGENT_TOKEN_CAP`",
		"<185k",
	}
	checkNoStaleThresholds := func(p string) {
		b, rErr := fs.ReadFile(FS, p)
		if rErr != nil {
			t.Fatalf("reading %s: %v", p, rErr)
		}
		s := string(b)
		for _, stale := range staleThresholds {
			if strings.Contains(s, stale) {
				t.Errorf("%s still contains stale threshold %q", p, stale)
			}
		}
	}
	if wErr := fs.WalkDir(FS, "antigravity", func(p string, d fs.DirEntry, err error) error {
		if err != nil {
			return err
		}
		if d.IsDir() || (!strings.HasSuffix(p, ".md") && !strings.HasSuffix(p, ".py")) {
			return nil
		}
		checkNoStaleThresholds(p)
		return nil
	}); wErr != nil {
		t.Fatalf("walking antigravity FS: %v", wErr)
	}
	checkNoStaleThresholds("tracks.yaml")

	for _, requiredPath := range []string{
		"antigravity/skills/baton-pass/SKILL.md",
		"antigravity/skills/antigravity-orchestration/SKILL.md",
		"antigravity/skills/future-model-router/references/model-map.md",
		"antigravity/GEMINI.md",
		"antigravity/templates/GEMINI-BASE.md",
		"tracks.yaml",
	} {
		b, rErr := fs.ReadFile(FS, requiredPath)
		if rErr != nil {
			t.Fatalf("reading %s: %v", requiredPath, rErr)
		}
		s := string(b)
		for _, needle := range []string{"512k", "310k", "350k"} {
			if !strings.Contains(s, needle) {
				t.Errorf("%s missing %q", requiredPath, needle)
			}
		}
	}

	hookEntries, err := fs.ReadDir(FS, "antigravity/hooks")
	if err != nil {
		t.Fatalf("reading antigravity/hooks: %v", err)
	}
	for _, entry := range hookEntries {
		if entry.IsDir() || !strings.HasSuffix(entry.Name(), ".py") {
			continue
		}
		p := path.Join("antigravity/hooks", entry.Name())
		b, rErr := fs.ReadFile(FS, p)
		if rErr != nil {
			t.Fatalf("reading %s: %v", p, rErr)
		}
		for idx, line := range strings.Split(string(b), "\n") {
			if idx == 0 && strings.HasPrefix(line, "#!") {
				continue
			}
			if strings.HasPrefix(strings.TrimSpace(line), "#") {
				t.Errorf("%s:%d starts with forbidden # comment: %q", p, idx+1, line)
			}
		}
	}

	if !strings.Contains(breakerStr, `tool_name == "send_message"`) || !strings.Contains(breakerStr, `not at_hard_ceiling`) {
		t.Errorf("autonomous_breaker.py missing Root send_message <450k baton exemption")
	}
}

func TestAntigravityCarbonHighSoleDefaultReviewerInvariants(t *testing.T) {
	t.Parallel()

	forbiddenDefaultOpusPhrases := []string{
		"Opus 5.5 High",
		"~133k",
		"fallback: `claude-opus-5-5-high`",
		"fallback `claude-opus-5-5-high`",
		"preserving weekly Anthropic Opus quota",
		"preserving weekly Opus quota",
		"saves weekly Opus quota",
		"without spending weekly Anthropic `Opus` quota",
		"cross-family high-deliberation",
		"`code-rev`: `claude-opus-5-5-high`",
		"`code-rev` (`claude-opus-5-5-high`",
		"`claude-opus-5-5-high` `code-rev`",
		"`claude-opus-5-5-high` (`code-rev`)",
		"`sec-rev` → `claude-opus-5-5-high`",
	}

	checkNoDefaultOpus := func(p string) {
		b, err := fs.ReadFile(FS, p)
		if err != nil {
			t.Fatalf("reading %s: %v", p, err)
		}
		s := string(b)
		for _, bad := range forbiddenDefaultOpusPhrases {
			if strings.Contains(s, bad) {
				t.Errorf("%s still contains default-Opus reviewer phrase %q", p, bad)
			}
		}
	}

	if err := fs.WalkDir(FS, "antigravity", func(p string, d fs.DirEntry, wErr error) error {
		if wErr != nil {
			return wErr
		}
		if d.IsDir() || !strings.HasSuffix(p, ".md") {
			return nil
		}
		checkNoDefaultOpus(p)
		return nil
	}); err != nil {
		t.Fatalf("walking antigravity markdown: %v", err)
	}
	checkNoDefaultOpus("tracks.yaml")

	for _, mustExplicitOptInPath := range []string{
		"antigravity/GEMINI.md",
		"antigravity/templates/GEMINI-BASE.md",
		"antigravity/skills/peer-pipeline-swarm/SKILL.md",
		"antigravity/skills/start/SKILL.md",
		"antigravity/skills/lifecycle/SKILL.md",
		"antigravity/skills/antigravity-orchestration/SKILL.md",
		"antigravity/skills/comprehensive-code-review/SKILL.md",
		"antigravity/skills/future-model-router/SKILL.md",
		"antigravity/skills/future-model-router/references/model-map.md",
	} {
		b, err := fs.ReadFile(FS, mustExplicitOptInPath)
		if err != nil {
			t.Fatalf("reading %s: %v", mustExplicitOptInPath, err)
		}
		s := string(b)
		if !strings.Contains(s, "gemini-4-neon-xhigh") {
			t.Errorf("%s missing gemini-4-neon-xhigh default reviewer", mustExplicitOptInPath)
		}
		low := strings.ToLower(s)
		if !strings.Contains(low, "explicitly") || !strings.Contains(low, "opus") {
			t.Errorf("%s missing explicit opt-in guard for Opus reviews", mustExplicitOptInPath)
		}
	}
}
