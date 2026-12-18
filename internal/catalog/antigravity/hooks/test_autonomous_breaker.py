#!/usr/bin/env python3
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

BREAKER_PY = os.path.join(os.path.dirname(os.path.abspath(__file__)), "autonomous_breaker.py")

class TestAutonomousBreaker(unittest.TestCase):

    def setUp(self):
        self.test_tmpdir = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.test_tmpdir, ignore_errors=True)

    def execute_breaker(self, payload, env=None):
        proc_env = os.environ.copy()
        proc_env["BREAKER_LOG_PATH"] = os.path.join(self.test_tmpdir, "breaker.jsonl")
        proc_env["BREAKER_STATE_DIR"] = self.test_tmpdir
        if env:
            proc_env.update(env)
        res = subprocess.run(
            [sys.executable, BREAKER_PY],
            input=json.dumps(payload),
            capture_output=True,
            text=True,
            env=proc_env
        )
        return res

    def write_jsonl(self, file_path, items):
        with open(file_path, "w", encoding="utf-8") as f:
            for item in items:
                f.write(json.dumps(item) + "\n")

    def test_passthrough_outputs_empty_stdout_never_allow(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            t_path = Path(tmpdir) / "transcript.jsonl"
            self.write_jsonl(t_path, [
                {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "hello"},
                {"step_index": 1, "source": "MODEL", "type": "PLANNER_RESPONSE", "tool_calls": [{"name": "read_file", "args": {"Path": "/tmp/a.py"}}]}
            ])
            payload = {
                "conversationId": "test-passthrough",
                "transcriptPath": str(t_path),
                "stepIdx": 3,
                "toolCall": {
                    "name": "view_file",
                    "args": {"AbsolutePath": "/tmp/b.py", "StartLine": 1, "EndLine": 800}
                }
            }
            res = self.execute_breaker(payload)
            self.assertEqual(res.returncode, 0)
            self.assertEqual(res.stdout, "")
            self.assertNotIn("allow", res.stdout)

    def test_tripwire1_blocks_exact_duplicate_call_in_window(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            t_path = Path(tmpdir) / "transcript.jsonl"
            self.write_jsonl(t_path, [
                {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "review"},
                {"step_index": 1, "source": "MODEL", "type": "PLANNER_RESPONSE", "tool_calls": [
                    {"name": "view_file", "args": {"AbsolutePath": "/tmp/x.rb", "StartLine": 1, "EndLine": 800}}
                ]},
                {"step_index": 2, "source": "MODEL", "type": "GENERIC", "content": "file contents"}
            ])
            payload = {
                "conversationId": "test-dup",
                "transcriptPath": str(t_path),
                "stepIdx": 4,
                "toolCall": {
                    "name": "read_file",
                    "args": {"Path": "/tmp/x.rb", "StartLine": 1, "EndLine": 800}
                }
            }
            res = self.execute_breaker(payload)
            self.assertEqual(res.returncode, 0)
            data = json.loads(res.stdout)
            self.assertEqual(data.get("decision"), "deny")
            self.assertIn("CIRCUIT BREAKER (Duplicate Call)", data.get("reason", ""))

    def test_tripwire1_blocks_view_file_repeated_around_readonly_command(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            t_path = Path(tmpdir) / "transcript.jsonl"
            self.write_jsonl(t_path, [
                {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "find caller"},
                {"step_index": 1, "source": "MODEL", "type": "PLANNER_RESPONSE", "tool_calls": [
                    {"name": "view_file", "args": {"AbsolutePath": "/tmp/x.rb", "StartLine": 1, "EndLine": 800}}
                ]},
                {"step_index": 2, "source": "SYSTEM", "type": "GENERIC", "content": "file contents"},
                {"step_index": 3, "source": "MODEL", "type": "PLANNER_RESPONSE", "tool_calls": [
                    {"name": "run_command", "args": {"CommandLine": "grep foo /tmp/x.rb"}}
                ]},
                {"step_index": 4, "source": "SYSTEM", "type": "GENERIC", "content": "The command exited with code 0."}
            ])
            payload = {
                "conversationId": "test-readonly-dup",
                "transcriptPath": str(t_path),
                "stepIdx": 6,
                "toolCall": {
                    "name": "view_file",
                    "args": {"AbsolutePath": "/tmp/x.rb", "StartLine": 1, "EndLine": 800}
                }
            }
            res = self.execute_breaker(payload)
            self.assertEqual(res.returncode, 0)
            data = json.loads(res.stdout)
            self.assertEqual(data.get("decision"), "deny")
            self.assertIn("CIRCUIT BREAKER (Duplicate Call)", data.get("reason", ""))

    def test_tripwire1_allows_different_line_ranges_or_mcp_ids(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            t_path = Path(tmpdir) / "transcript.jsonl"
            self.write_jsonl(t_path, [
                {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "read more"},
                {"step_index": 1, "source": "MODEL", "type": "PLANNER_RESPONSE", "tool_calls": [
                    {"name": "view_file", "args": {"AbsolutePath": "/tmp/x.rb", "StartLine": 1, "EndLine": 800}}
                ]},
                {"step_index": 2, "source": "MODEL", "type": "PLANNER_RESPONSE", "tool_calls": [
                    {"name": "call_mcp_tool", "args": {"ServerName": "openwhispr", "ToolName": "get_note", "Arguments": {"id": "note-1"}}}
                ]}
            ])
            payload_view = {
                "conversationId": "test-diff-args",
                "transcriptPath": str(t_path),
                "stepIdx": 4,
                "toolCall": {
                    "name": "view_file",
                    "args": {"AbsolutePath": "/tmp/x.rb", "StartLine": 801, "EndLine": 1600}
                }
            }
            res_view = self.execute_breaker(payload_view)
            self.assertEqual(res_view.returncode, 0)
            self.assertEqual(res_view.stdout, "")

            payload_mcp = {
                "conversationId": "test-diff-args",
                "transcriptPath": str(t_path),
                "stepIdx": 5,
                "toolCall": {
                    "name": "call_mcp_tool",
                    "args": {"ServerName": "openwhispr", "ToolName": "get_note", "Arguments": {"id": "note-2"}}
                }
            }
            res_mcp = self.execute_breaker(payload_mcp)
            self.assertEqual(res_mcp.returncode, 0)
            self.assertEqual(res_mcp.stdout, "")

    def test_tripwire1_allows_re_read_or_re_test_after_file_edit(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            t_path = Path(tmpdir) / "transcript.jsonl"
            self.write_jsonl(t_path, [
                {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "edit and re-read"},
                {"step_index": 1, "source": "MODEL", "type": "PLANNER_RESPONSE", "tool_calls": [
                    {"name": "view_file", "args": {"AbsolutePath": "/tmp/x.rb", "StartLine": 1, "EndLine": 800}}
                ]},
                {"step_index": 2, "source": "MODEL", "type": "PLANNER_RESPONSE", "tool_calls": [
                    {"name": "replace_file_content", "args": {"TargetFile": "/tmp/x.rb", "TargetContent": "a", "ReplacementContent": "b"}}
                ]}
            ])
            payload_read = {
                "conversationId": "test-reset-edit",
                "transcriptPath": str(t_path),
                "stepIdx": 4,
                "toolCall": {
                    "name": "view_file",
                    "args": {"AbsolutePath": "/tmp/x.rb", "StartLine": 1, "EndLine": 800}
                }
            }
            res_read = self.execute_breaker(payload_read)
            self.assertEqual(res_read.returncode, 0)
            self.assertEqual(res_read.stdout, "")

            self.write_jsonl(t_path, [
                {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "test and edit"},
                {"step_index": 1, "source": "MODEL", "type": "PLANNER_RESPONSE", "tool_calls": [
                    {"name": "run_command", "args": {"CommandLine": "pytest"}}
                ]},
                {"step_index": 2, "source": "MODEL", "type": "PLANNER_RESPONSE", "tool_calls": [
                    {"name": "edit_file", "args": {"Path": "/tmp/x.rb", "Target": "a", "Replacement": "b"}}
                ]}
            ])
            payload_test = {
                "conversationId": "test-reset-edit",
                "transcriptPath": str(t_path),
                "stepIdx": 4,
                "toolCall": {
                    "name": "run_command",
                    "args": {"CommandLine": "pytest"}
                }
            }
            res_test = self.execute_breaker(payload_test)
            self.assertEqual(res_test.returncode, 0)
            self.assertEqual(res_test.stdout, "")

    def test_tripwire1_decodes_json_encoded_arg_strings(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            t_path = Path(tmpdir) / "transcript.jsonl"
            self.write_jsonl(t_path, [
                {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "list files"},
                {"step_index": 1, "source": "MODEL", "type": "PLANNER_RESPONSE", "tool_calls": [
                    {"name": "run_command", "args": {"CommandLine": "\"ls -la /tmp\""}}
                ]},
                {"step_index": 2, "source": "MODEL", "type": "GENERIC", "content": "output"}
            ])
            payload = {
                "conversationId": "test-json-decode",
                "transcriptPath": str(t_path),
                "stepIdx": 4,
                "toolCall": {
                    "name": "run_command",
                    "args": {"CommandLine": "ls -la /tmp"}
                }
            }
            res = self.execute_breaker(payload)
            self.assertEqual(res.returncode, 0)
            data = json.loads(res.stdout)
            self.assertEqual(data.get("decision"), "deny")
            self.assertIn("CIRCUIT BREAKER (Duplicate Call)", data.get("reason", ""))

    def test_tripwire1_resets_across_user_input(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            t_path = Path(tmpdir) / "transcript.jsonl"
            self.write_jsonl(t_path, [
                {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "turn 1"},
                {"step_index": 1, "source": "MODEL", "type": "PLANNER_RESPONSE", "tool_calls": [
                    {"name": "view_file", "args": {"AbsolutePath": "/tmp/x.rb", "StartLine": 1, "EndLine": 800}}
                ]},
                {"step_index": 2, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "turn 2"}
            ])
            payload = {
                "conversationId": "test-user-reset",
                "transcriptPath": str(t_path),
                "stepIdx": 4,
                "toolCall": {
                    "name": "view_file",
                    "args": {"AbsolutePath": "/tmp/x.rb", "StartLine": 1, "EndLine": 800}
                }
            }
            res = self.execute_breaker(payload)
            self.assertEqual(res.returncode, 0)
            self.assertEqual(res.stdout, "")

    def test_tripwire2_counts_run_command_and_blocks_subagent_after_explore_budget(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            t_path = Path(tmpdir) / "transcript.jsonl"
            subagent_steps = [
                {"step_index": 0, "source": "SYSTEM", "type": "SYSTEM_MESSAGE", "content": "subagent start"}
            ]
            step_idx = 1
            for i in range(12):
                subagent_steps.append({
                    "step_index": step_idx, "source": "MODEL", "type": "PLANNER_RESPONSE",
                    "tool_calls": [{"name": "run_command", "args": {"CommandLine": f"find . -name file_{i}.rb"}}]
                })
                step_idx += 2
            for i in range(6):
                subagent_steps.append({
                    "step_index": step_idx, "source": "MODEL", "type": "PLANNER_RESPONSE",
                    "tool_calls": [{"name": "call_mcp_tool", "args": {"ServerName": "openwhispr", "ToolName": "get_note", "Arguments": {"id": f"note_{i}"}}}]
                })
                step_idx += 2
            for i in range(2):
                subagent_steps.append({
                    "step_index": step_idx, "source": "MODEL", "type": "PLANNER_RESPONSE",
                    "tool_calls": [{"name": "view_file", "args": {"AbsolutePath": f"/tmp/source_{i}.rb", "StartLine": 1, "EndLine": 800}}]
                })
                step_idx += 2

            self.write_jsonl(t_path, subagent_steps)
            payload = {
                "conversationId": "subagent-budget-test",
                "transcriptPath": str(t_path),
                "stepIdx": step_idx + 1,
                "toolCall": {
                    "name": "read_file",
                    "args": {"Path": "/tmp/new_source.rb", "StartLine": 1, "EndLine": 800}
                }
            }
            res = self.execute_breaker(payload, env={"BREAKER_SUBAGENT_EXPLORE_MAX": "20"})
            self.assertEqual(res.returncode, 0)
            data = json.loads(res.stdout)
            self.assertEqual(data.get("decision"), "deny")
            self.assertIn("CIRCUIT BREAKER (Subagent Exploration Budget Reached)", data.get("reason", ""))

    def test_tripwire2_never_blocks_main_session_exploration(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            t_path = Path(tmpdir) / "transcript.jsonl"
            main_steps = [
                {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "explore widely"}
            ]
            step_idx = 1
            for i in range(30):
                main_steps.append({
                    "step_index": step_idx, "source": "MODEL", "type": "PLANNER_RESPONSE",
                    "tool_calls": [{"name": "run_command", "args": {"CommandLine": f"echo exploratory_{i}"}}]
                })
                step_idx += 2
            self.write_jsonl(t_path, main_steps)
            payload = {
                "conversationId": "main-no-budget",
                "transcriptPath": str(t_path),
                "stepIdx": step_idx + 1,
                "toolCall": {
                    "name": "view_file",
                    "args": {"AbsolutePath": "/tmp/another.rb", "StartLine": 1, "EndLine": 800}
                }
            }
            res = self.execute_breaker(payload)
            self.assertEqual(res.returncode, 0)
            self.assertEqual(res.stdout, "")

    def test_tripwire3_blocks_subagent_after_4_consecutive_test_failures(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            t_path = Path(tmpdir) / "transcript.jsonl"
            test_commands = [
                "npx vitest run test/a.spec.ts",
                "bundle exec rspec spec/models/a_spec.rb",
                "pytest tests/test_a.py",
                "go test ./pkg/..."
            ]
            steps = [
                {"step_index": 0, "source": "SYSTEM", "type": "SYSTEM_MESSAGE", "content": "subagent start"}
            ]
            step_idx = 1
            for cmd in test_commands:
                steps.append({
                    "step_index": step_idx, "source": "MODEL", "type": "PLANNER_RESPONSE",
                    "tool_calls": [{"name": "run_command", "args": {"CommandLine": cmd}}]
                })
                step_idx += 1
                steps.append({
                    "step_index": step_idx, "source": "SYSTEM", "type": "GENERIC",
                    "content": "The command exited with code 1."
                })
                step_idx += 1
            self.write_jsonl(t_path, steps)

            payload_cmd = {
                "conversationId": "subagent-strikes",
                "transcriptPath": str(t_path),
                "stepIdx": step_idx + 1,
                "toolCall": {
                    "name": "run_command",
                    "args": {"CommandLine": "go test ./pkg/..."}
                }
            }
            res_cmd = self.execute_breaker(payload_cmd)
            self.assertEqual(res_cmd.returncode, 0)
            data_cmd = json.loads(res_cmd.stdout)
            self.assertEqual(data_cmd.get("decision"), "deny")
            self.assertIn("CIRCUIT BREAKER (4-Strike Test-Fix Escalation)", data_cmd.get("reason", ""))

            payload_edit = {
                "conversationId": "subagent-strikes",
                "transcriptPath": str(t_path),
                "stepIdx": step_idx + 1,
                "toolCall": {
                    "name": "edit_file",
                    "args": {"Path": "/tmp/fix.go", "Target": "foo", "Replacement": "bar"}
                }
            }
            res_edit = self.execute_breaker(payload_edit)
            self.assertEqual(res_edit.returncode, 0)
            data_edit = json.loads(res_edit.stdout)
            self.assertEqual(data_edit.get("decision"), "deny")
            self.assertIn("CIRCUIT BREAKER (4-Strike Test-Fix Escalation)", data_edit.get("reason", ""))

    def test_tripwire3_resets_when_a_test_passes(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            t_path = Path(tmpdir) / "transcript.jsonl"
            steps = [
                {"step_index": 0, "source": "SYSTEM", "type": "SYSTEM_MESSAGE", "content": "subagent start"}
            ]
            step_idx = 1
            for _ in range(3):
                steps.append({
                    "step_index": step_idx, "source": "MODEL", "type": "PLANNER_RESPONSE",
                    "tool_calls": [{"name": "run_command", "args": {"CommandLine": "pytest tests/test_foo.py"}}]
                })
                step_idx += 1
                steps.append({
                    "step_index": step_idx, "source": "SYSTEM", "type": "GENERIC",
                    "content": "The command exited with code 1."
                })
                step_idx += 1

            steps.append({
                "step_index": step_idx, "source": "MODEL", "type": "PLANNER_RESPONSE",
                "tool_calls": [{"name": "run_command", "args": {"CommandLine": "pytest tests/test_foo.py"}}]
            })
            step_idx += 1
            steps.append({
                "step_index": step_idx, "source": "SYSTEM", "type": "GENERIC",
                "content": "The command exited with code 0."
            })
            step_idx += 1

            steps.append({
                "step_index": step_idx, "source": "MODEL", "type": "PLANNER_RESPONSE",
                "tool_calls": [{"name": "run_command", "args": {"CommandLine": "pytest tests/test_foo.py"}}]
            })
            step_idx += 1
            steps.append({
                "step_index": step_idx, "source": "SYSTEM", "type": "GENERIC",
                "content": "The command exited with code 1."
            })
            step_idx += 1

            self.write_jsonl(t_path, steps)
            payload = {
                "conversationId": "subagent-test-reset",
                "transcriptPath": str(t_path),
                "stepIdx": step_idx + 1,
                "toolCall": {
                    "name": "edit_file",
                    "args": {"Path": "/tmp/fix.py", "Target": "x", "Replacement": "y"}
                }
            }
            res = self.execute_breaker(payload)
            self.assertEqual(res.returncode, 0)
            self.assertEqual(res.stdout, "")

    def test_truncated_tool_calls_and_fail_open(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            t_path = Path(tmpdir) / "transcript.jsonl"
            t_full_path = Path(tmpdir) / "transcript_full.jsonl"
            self.write_jsonl(t_path, [
                {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "check truncated"},
                {
                    "step_index": 1,
                    "source": "MODEL",
                    "type": "PLANNER_RESPONSE",
                    "truncated_fields": ["tool_calls"],
                    "tool_calls": []
                }
            ])
            self.write_jsonl(t_full_path, [
                {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "check truncated"},
                {
                    "step_index": 1,
                    "source": "MODEL",
                    "type": "PLANNER_RESPONSE",
                    "tool_calls": [{"name": "read_file", "args": {"Path": "/tmp/full.txt", "StartLine": 1, "EndLine": 800}}]
                }
            ])
            payload_trunc = {
                "conversationId": "trunc-test",
                "transcriptPath": str(t_path),
                "stepIdx": 3,
                "toolCall": {
                    "name": "view_file",
                    "args": {"AbsolutePath": "/tmp/full.txt", "StartLine": 1, "EndLine": 800}
                }
            }
            res_trunc = self.execute_breaker(payload_trunc)
            self.assertEqual(res_trunc.returncode, 0)
            data_trunc = json.loads(res_trunc.stdout)
            self.assertEqual(data_trunc.get("decision"), "deny")
            self.assertIn("CIRCUIT BREAKER (Duplicate Call)", data_trunc.get("reason", ""))

            payload_missing = {
                "conversationId": "missing-file",
                "transcriptPath": "/tmp/does-not-exist-transcript.jsonl",
                "stepIdx": 1,
                "toolCall": {"name": "read_file", "args": {"Path": "/tmp/foo"}}
            }
            res_missing = self.execute_breaker(payload_missing)
            self.assertEqual(res_missing.returncode, 0)
            self.assertEqual(res_missing.stdout, "")

            malformed_path = Path(tmpdir) / "malformed.jsonl"
            with open(malformed_path, "w") as f:
                f.write("not json\n")
            payload_malformed = {
                "conversationId": "malformed-test",
                "transcriptPath": str(malformed_path),
                "stepIdx": 1,
                "toolCall": {"name": "read_file", "args": {"Path": "/tmp/foo"}}
            }
            res_malformed = self.execute_breaker(payload_malformed)
            self.assertEqual(res_malformed.returncode, 0)
            self.assertEqual(res_malformed.stdout, "")

            payload_exit1 = {
                "conversationId": "exit-tool-test",
                "transcriptPath": str(t_path),
                "stepIdx": 3,
                "toolCall": {"name": "write_file", "args": {"Path": "/tmp/foo", "Content": "bar"}}
            }
            self.assertEqual(self.execute_breaker(payload_exit1).stdout, "")

            payload_exit2 = {
                "conversationId": "exit-tool-test",
                "transcriptPath": str(t_path),
                "stepIdx": 3,
                "toolCall": {"name": "write_to_file", "args": {"TargetFile": "/tmp/foo", "CodeContent": "bar"}}
            }
            self.assertEqual(self.execute_breaker(payload_exit2).stdout, "")

            payload_exit3 = {
                "conversationId": "exit-tool-test",
                "transcriptPath": str(t_path),
                "stepIdx": 3,
                "toolCall": {"name": "send_message", "args": {"Recipient": "parent", "Message": "done"}}
            }
            self.assertEqual(self.execute_breaker(payload_exit3).stdout, "")

            payload_null_conv = {
                "conversationId": None,
                "transcriptPath": None,
                "stepIdx": 1,
                "toolCall": {"name": "read_file", "args": {"Path": "/tmp/foo"}}
            }
            res_null = self.execute_breaker(payload_null_conv, env={"BREAKER_DUP_WINDOW": "not-an-int"})
            self.assertEqual(res_null.returncode, 0)
            self.assertEqual(res_null.stdout, "")

            payload_bad_env = {
                "conversationId": "exit-tool-test",
                "transcriptPath": str(t_path),
                "stepIdx": 1,
                "toolCall": {"name": "read_file", "args": {"Path": "/tmp/foo"}}
            }
            res_bad_env = self.execute_breaker(payload_bad_env, env={"BREAKER_DUP_WINDOW": "not-an-int"})
            self.assertEqual(res_bad_env.returncode, 0)
            self.assertEqual(res_bad_env.stdout, "")

    def test_live_inflight_planner_response_in_transcript_does_not_self_block(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            t_path = Path(tmpdir) / "transcript.jsonl"
            t_full_path = Path(tmpdir) / "transcript_full.jsonl"
            turn1_steps = [
                {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "read 3 files"},
                {
                    "step_index": 1,
                    "source": "MODEL",
                    "type": "PLANNER_RESPONSE",
                    "tool_calls": [
                        {"name": "read_file", "args": {"Path": "\"/tmp/f1.rb\""}},
                        {"name": "read_file", "args": {"Path": "\"/tmp/f2.rb\""}},
                        {"name": "read_file", "args": {"Path": "\"/tmp/f3.rb\""}}
                    ]
                }
            ]
            self.write_jsonl(t_path, turn1_steps)
            self.write_jsonl(t_full_path, turn1_steps)

            for idx, path_str in [(2, "/tmp/f1.rb"), (3, "/tmp/f2.rb"), (4, "/tmp/f3.rb")]:
                res = self.execute_breaker({
                    "conversationId": "live-inflight",
                    "transcriptPath": str(t_full_path),
                    "stepIdx": idx,
                    "toolCall": {"name": "read_file", "args": {"Path": path_str}}
                })
                self.assertEqual(res.returncode, 0)
                self.assertEqual(res.stdout, "")

            turn2_steps = turn1_steps + [
                {"step_index": 2, "source": "MODEL", "type": "GENERIC", "content": "f1"},
                {"step_index": 3, "source": "MODEL", "type": "GENERIC", "content": "f2"},
                {"step_index": 4, "source": "MODEL", "type": "GENERIC", "content": "f3"},
                {
                    "step_index": 5,
                    "source": "MODEL",
                    "type": "PLANNER_RESPONSE",
                    "tool_calls": [
                        {"name": "read_file", "args": {"Path": "\"/tmp/f1.rb\""}}
                    ]
                }
            ]
            self.write_jsonl(t_path, turn2_steps)
            self.write_jsonl(t_full_path, turn2_steps)

            res_dup = self.execute_breaker({
                "conversationId": "live-inflight",
                "transcriptPath": str(t_full_path),
                "stepIdx": 6,
                "toolCall": {"name": "read_file", "args": {"Path": "/tmp/f1.rb"}}
            })
            self.assertEqual(res_dup.returncode, 0)
            data_dup = json.loads(res_dup.stdout)
            self.assertEqual(data_dup.get("decision"), "deny")
            self.assertIn("CIRCUIT BREAKER (Duplicate Call)", data_dup.get("reason", ""))

    def test_task9_deny_writes_log_line(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            t_path = Path(tmpdir) / "transcript.jsonl"
            log_path = Path(tmpdir) / "breaker.jsonl"
            self.write_jsonl(t_path, [
                {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "review"},
                {"step_index": 1, "source": "MODEL", "type": "PLANNER_RESPONSE", "tool_calls": [
                    {"name": "view_file", "args": {"AbsolutePath": "/tmp/x.rb", "StartLine": 1, "EndLine": 800}}
                ]},
            ])
            payload = {
                "conversationId": "test-c1-log",
                "transcriptPath": str(t_path),
                "stepIdx": 3,
                "toolCall": {
                    "name": "read_file",
                    "args": {"Path": "/tmp/x.rb", "StartLine": 1, "EndLine": 800}
                }
            }
            res = self.execute_breaker(payload, env={"BREAKER_LOG_PATH": str(log_path)})
            self.assertEqual(res.returncode, 0)
            data = json.loads(res.stdout)
            self.assertEqual(data.get("decision"), "deny")
            self.assertTrue(log_path.exists())
            with open(log_path, "r", encoding="utf-8") as f:
                log_lines = [json.loads(line) for line in f if line.strip()]
            self.assertEqual(len(log_lines), 1)
            entry = log_lines[0]
            self.assertEqual(entry["conversation_id"], "test-c1-log")
            self.assertEqual(entry["is_subagent"], False)
            self.assertEqual(entry["rule"], "DUP")
            self.assertEqual(entry["mode"], "enforce")
            self.assertEqual(entry["target"], "/tmp/x.rb")
            self.assertIn("ts", entry)

    def test_task9_log_mode_allows_and_logs(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            t_path = Path(tmpdir) / "transcript.jsonl"
            log_path = Path(tmpdir) / "breaker.jsonl"
            self.write_jsonl(t_path, [
                {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "review"},
                {"step_index": 1, "source": "MODEL", "type": "PLANNER_RESPONSE", "tool_calls": [
                    {"name": "view_file", "args": {"AbsolutePath": "/tmp/x.rb", "StartLine": 1, "EndLine": 800}}
                ]},
            ])
            payload = {
                "conversationId": "test-c2-mode-log",
                "transcriptPath": str(t_path),
                "stepIdx": 3,
                "toolCall": {
                    "name": "read_file",
                    "args": {"Path": "/tmp/x.rb", "StartLine": 1, "EndLine": 800}
                }
            }
            res = self.execute_breaker(payload, env={"BREAKER_LOG_PATH": str(log_path), "BREAKER_DUP_MODE": "log"})
            self.assertEqual(res.returncode, 0)
            self.assertEqual(res.stdout, "")
            self.assertTrue(log_path.exists())
            with open(log_path, "r", encoding="utf-8") as f:
                log_lines = [json.loads(line) for line in f if line.strip()]
            self.assertEqual(len(log_lines), 1)
            self.assertEqual(log_lines[0]["mode"], "log")
            self.assertEqual(log_lines[0]["rule"], "DUP")

    def test_task9_off_mode_does_nothing(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            t_path = Path(tmpdir) / "transcript.jsonl"
            log_path = Path(tmpdir) / "breaker.jsonl"
            self.write_jsonl(t_path, [
                {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "review"},
                {"step_index": 1, "source": "MODEL", "type": "PLANNER_RESPONSE", "tool_calls": [
                    {"name": "view_file", "args": {"AbsolutePath": "/tmp/x.rb", "StartLine": 1, "EndLine": 800}}
                ]},
            ])
            payload = {
                "conversationId": "test-c2-mode-off",
                "transcriptPath": str(t_path),
                "stepIdx": 3,
                "toolCall": {
                    "name": "read_file",
                    "args": {"Path": "/tmp/x.rb", "StartLine": 1, "EndLine": 800}
                }
            }
            res = self.execute_breaker(payload, env={"BREAKER_LOG_PATH": str(log_path), "BREAKER_DUP_MODE": "off"})
            self.assertEqual(res.returncode, 0)
            self.assertEqual(res.stdout, "")
            self.assertFalse(log_path.exists())

    def test_task9_unwritable_log_path_preserves_decision(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            t_path = Path(tmpdir) / "transcript.jsonl"
            self.write_jsonl(t_path, [
                {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "review"},
                {"step_index": 1, "source": "MODEL", "type": "PLANNER_RESPONSE", "tool_calls": [
                    {"name": "view_file", "args": {"AbsolutePath": "/tmp/x.rb", "StartLine": 1, "EndLine": 800}}
                ]},
            ])
            payload = {
                "conversationId": "test-c1-unwritable",
                "transcriptPath": str(t_path),
                "stepIdx": 3,
                "toolCall": {
                    "name": "read_file",
                    "args": {"Path": "/tmp/x.rb", "StartLine": 1, "EndLine": 800}
                }
            }
            res = self.execute_breaker(payload, env={"BREAKER_LOG_PATH": "/nonexistent-root/x/y.jsonl"})
            self.assertEqual(res.returncode, 0)
            data = json.loads(res.stdout)
            self.assertEqual(data.get("decision"), "deny")
            self.assertIn("CIRCUIT BREAKER (Duplicate Call)", data.get("reason", ""))

    def test_probe_tripwire_2_probes_allow_3rd_denies(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            t_path = Path(tmpdir) / "transcript.jsonl"
            self.write_jsonl(t_path, [
                {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "probe file"},
                {"step_index": 1, "source": "MODEL", "type": "PLANNER_RESPONSE", "tool_calls": [
                    {"name": "run_command", "args": {"CommandLine": "python3 -c \"open('/tmp/output.txt').read()\""}}
                ]},
                {"step_index": 2, "source": "SYSTEM", "type": "GENERIC", "content": "done"},
                {"step_index": 3, "source": "MODEL", "type": "PLANNER_RESPONSE", "tool_calls": [
                    {"name": "run_command", "args": {"CommandLine": "python3 -c \"import json; json.load(open('/tmp/output.txt'))\""}}
                ]},
                {"step_index": 4, "source": "SYSTEM", "type": "GENERIC", "content": "done"},
            ])
            payload_allow = {
                "conversationId": "test-probe-2",
                "transcriptPath": str(t_path),
                "stepIdx": 3,
                "toolCall": {
                    "name": "run_command",
                    "args": {"CommandLine": "python3 -c \"import json; json.load(open('/tmp/output.txt'))\""}
                }
            }
            res_allow = self.execute_breaker(payload_allow, env={"BREAKER_PROBE_MODE": "enforce", "BREAKER_DUP_MODE": "off"})
            self.assertEqual(res_allow.returncode, 0)

            payload_deny = {
                "conversationId": "test-probe-3",
                "transcriptPath": str(t_path),
                "stepIdx": 5,
                "toolCall": {
                    "name": "run_command",
                    "args": {"CommandLine": "python3 -c \"len(open('/tmp/output.txt').readlines())\""}
                }
            }
            res_deny = self.execute_breaker(payload_deny, env={"BREAKER_PROBE_MODE": "enforce", "BREAKER_DUP_MODE": "off"})
            self.assertEqual(res_deny.returncode, 0)
            data = json.loads(res_deny.stdout)
            self.assertEqual(data.get("decision"), "deny")
            self.assertIn("3rd inline probe of /tmp/output.txt", data.get("reason", ""))
            self.assertIn("write /tmp/parse_output.py once and run it", data.get("reason", ""))

    def test_probe_tripwire_probes_of_3_different_paths_allow(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            t_path = Path(tmpdir) / "transcript.jsonl"
            self.write_jsonl(t_path, [
                {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "probe 3 files"},
                {"step_index": 1, "source": "MODEL", "type": "PLANNER_RESPONSE", "tool_calls": [
                    {"name": "run_command", "args": {"CommandLine": "python3 -c \"open('/tmp/a.txt')\""}}
                ]},
                {"step_index": 2, "source": "MODEL", "type": "PLANNER_RESPONSE", "tool_calls": [
                    {"name": "run_command", "args": {"CommandLine": "python3 -c \"open('/tmp/b.txt')\""}}
                ]},
            ])
            payload = {
                "conversationId": "test-probe-diff",
                "transcriptPath": str(t_path),
                "stepIdx": 4,
                "toolCall": {
                    "name": "run_command",
                    "args": {"CommandLine": "python3 -c \"open('/tmp/c.txt')\""}
                }
            }
            res = self.execute_breaker(payload, env={"BREAKER_PROBE_MODE": "enforce"})
            self.assertEqual(res.returncode, 0)
            self.assertEqual(res.stdout, "")

    def test_probe_tripwire_user_input_resets(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            t_path = Path(tmpdir) / "transcript.jsonl"
            self.write_jsonl(t_path, [
                {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "probe 1"},
                {"step_index": 1, "source": "MODEL", "type": "PLANNER_RESPONSE", "tool_calls": [
                    {"name": "run_command", "args": {"CommandLine": "python3 -c \"open('/tmp/output.txt')\""}}
                ]},
                {"step_index": 2, "source": "MODEL", "type": "PLANNER_RESPONSE", "tool_calls": [
                    {"name": "run_command", "args": {"CommandLine": "python3 -c \"len(open('/tmp/output.txt').read())\""}}
                ]},
                {"step_index": 3, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "probe 2"},
            ])
            payload = {
                "conversationId": "test-probe-reset",
                "transcriptPath": str(t_path),
                "stepIdx": 5,
                "toolCall": {
                    "name": "run_command",
                    "args": {"CommandLine": "python3 -c \"open('/tmp/output.txt').close()\""}
                }
            }
            res = self.execute_breaker(payload, env={"BREAKER_PROBE_MODE": "enforce"})
            self.assertEqual(res.returncode, 0)
            self.assertEqual(res.stdout, "")

    def test_probe_tripwire_script_file_allows(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            t_path = Path(tmpdir) / "transcript.jsonl"
            steps = [{"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "run scripts"}]
            for i in range(4):
                steps.append({
                    "step_index": i + 1, "source": "MODEL", "type": "PLANNER_RESPONSE",
                    "tool_calls": [{"name": "run_command", "args": {"CommandLine": f"python3 /tmp/parse.py /tmp/output.txt --part {i}"}}]
                })
            self.write_jsonl(t_path, steps)
            payload = {
                "conversationId": "test-probe-script",
                "transcriptPath": str(t_path),
                "stepIdx": 6,
                "toolCall": {
                    "name": "run_command",
                    "args": {"CommandLine": "python3 /tmp/parse.py /tmp/output.txt --part 4"}
                }
            }
            res = self.execute_breaker(payload, env={"BREAKER_PROBE_MODE": "enforce"})
            self.assertEqual(res.returncode, 0)
            self.assertEqual(res.stdout, "")

    def test_probe_tripwire_no_path_allows(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            t_path = Path(tmpdir) / "transcript.jsonl"
            steps = [{"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "run inline math"}]
            for i in range(4):
                steps.append({
                    "step_index": i + 1, "source": "MODEL", "type": "PLANNER_RESPONSE",
                    "tool_calls": [{"name": "run_command", "args": {"CommandLine": f"python3 -c \"print({i})\""}}]
                })
            self.write_jsonl(t_path, steps)
            payload = {
                "conversationId": "test-probe-nopath",
                "transcriptPath": str(t_path),
                "stepIdx": 6,
                "toolCall": {
                    "name": "run_command",
                    "args": {"CommandLine": "python3 -c \"print(5)\""}
                }
            }
            res = self.execute_breaker(payload, env={"BREAKER_PROBE_MODE": "enforce"})
            self.assertEqual(res.returncode, 0)
            self.assertEqual(res.stdout, "")

    def test_probe_tripwire_single_quotes_and_pipe_regex(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            t_path = Path(tmpdir) / "transcript.jsonl"
            cmd_pipe = "python3 -c 'import re; print(re.search(r\"foo|bar\", open(\"/tmp/output.txt\").read()))'"
            self.write_jsonl(t_path, [
                {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "pipe regex"},
                {"step_index": 1, "source": "MODEL", "type": "PLANNER_RESPONSE", "tool_calls": [
                    {"name": "run_command", "args": {"CommandLine": cmd_pipe}}
                ]},
                {"step_index": 2, "source": "SYSTEM", "type": "GENERIC", "content": "match"},
                {"step_index": 3, "source": "MODEL", "type": "PLANNER_RESPONSE", "tool_calls": [
                    {"name": "run_command", "args": {"CommandLine": "python3 -c 'print(open(\"/tmp/output.txt\").read(10))'"}}
                ]},
                {"step_index": 4, "source": "SYSTEM", "type": "GENERIC", "content": "done"},
            ])
            payload = {
                "conversationId": "test-probe-pipe",
                "transcriptPath": str(t_path),
                "stepIdx": 6,
                "toolCall": {
                    "name": "run_command",
                    "args": {"CommandLine": cmd_pipe}
                }
            }
            res = self.execute_breaker(payload, env={"BREAKER_PROBE_MODE": "enforce", "BREAKER_DUP_MODE": "off", "BREAKER_TRUELOOP_MODE": "off"})
            self.assertEqual(res.returncode, 0)
            data = json.loads(res.stdout)
            self.assertEqual(data.get("decision"), "deny")
            self.assertIn("3rd inline probe of /tmp/output.txt", data.get("reason", ""))

    def test_probe_tripwire_edit_resets(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            t_path = Path(tmpdir) / "transcript.jsonl"
            self.write_jsonl(t_path, [
                {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "probe and edit"},
                {"step_index": 1, "source": "MODEL", "type": "PLANNER_RESPONSE", "tool_calls": [
                    {"name": "run_command", "args": {"CommandLine": "python3 -c \"open('/tmp/output.txt')\""}}
                ]},
                {"step_index": 2, "source": "MODEL", "type": "PLANNER_RESPONSE", "tool_calls": [
                    {"name": "run_command", "args": {"CommandLine": "python3 -c \"len(open('/tmp/output.txt').read())\""}}
                ]},
                {"step_index": 3, "source": "MODEL", "type": "PLANNER_RESPONSE", "tool_calls": [
                    {"name": "edit_file", "args": {"Path": "/tmp/output.txt", "Target": "old", "Replacement": "new"}}
                ]},
            ])
            payload = {
                "conversationId": "test-probe-edit-reset",
                "transcriptPath": str(t_path),
                "stepIdx": 5,
                "toolCall": {
                    "name": "run_command",
                    "args": {"CommandLine": "python3 -c \"open('/tmp/output.txt').read()\""}
                }
            }
            res = self.execute_breaker(payload, env={"BREAKER_PROBE_MODE": "enforce"})
            self.assertEqual(res.returncode, 0)
            self.assertEqual(res.stdout, "")

    def test_probe_tripwire_default_enforce_mode_denies_and_log_override_allows(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            t_path = Path(tmpdir) / "transcript.jsonl"
            log_path = Path(tmpdir) / "breaker.jsonl"
            self.write_jsonl(t_path, [
                {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "probe default mode"},
                {"step_index": 1, "source": "MODEL", "type": "PLANNER_RESPONSE", "tool_calls": [
                    {"name": "run_command", "args": {"CommandLine": "python3 -c \"open('/tmp/output.txt')\""}}
                ]},
                {"step_index": 2, "source": "SYSTEM", "type": "GENERIC", "content": "1"},
                {"step_index": 3, "source": "MODEL", "type": "PLANNER_RESPONSE", "tool_calls": [
                    {"name": "run_command", "args": {"CommandLine": "python3 -c \"open('/tmp/output.txt').read()\""}}
                ]},
                {"step_index": 4, "source": "SYSTEM", "type": "GENERIC", "content": "2"},
            ])
            payload = {
                "conversationId": "test-probe-default-enforce",
                "transcriptPath": str(t_path),
                "stepIdx": 5,
                "toolCall": {
                    "name": "run_command",
                    "args": {"CommandLine": "python3 -c \"open('/tmp/output.txt').close()\""}
                }
            }
            res = self.execute_breaker(payload, env={"BREAKER_LOG_PATH": str(log_path), "BREAKER_DUP_MODE": "off"})
            self.assertEqual(res.returncode, 0)
            data = json.loads(res.stdout)
            self.assertEqual(data.get("decision"), "deny")
            self.assertTrue(log_path.exists())
            with open(log_path, "r", encoding="utf-8") as f:
                logs = [json.loads(line) for line in f if line.strip()]
            self.assertEqual(len(logs), 1)
            self.assertEqual(logs[0]["rule"], "PROBE")
            self.assertEqual(logs[0]["mode"], "enforce")

            res_log = self.execute_breaker(payload, env={"BREAKER_LOG_PATH": str(log_path), "BREAKER_PROBE_MODE": "log", "BREAKER_DUP_MODE": "off"})
            self.assertEqual(res_log.returncode, 0)
            self.assertEqual(res_log.stdout, "")

    def test_true_loop_5_distinct_ranges_allow(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            t_path = Path(tmpdir) / "transcript.jsonl"
            steps = [{"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "distinct ranges"}]
            ranges = [(1, 50), (51, 100), (101, 150), (151, 200)]
            for i, r in enumerate(ranges):
                steps.append({
                    "step_index": i + 1, "source": "MODEL", "type": "PLANNER_RESPONSE",
                    "tool_calls": [{"name": "read_file", "args": {"Path": "/tmp/source.py", "StartLine": r[0], "EndLine": r[1]}}]
                })
            self.write_jsonl(t_path, steps)
            payload = {
                "conversationId": "test-distinct-ranges",
                "transcriptPath": str(t_path),
                "stepIdx": 6,
                "toolCall": {
                    "name": "read_file",
                    "args": {"Path": "/tmp/source.py", "StartLine": 201, "EndLine": 250}
                }
            }
            res = self.execute_breaker(payload, env={"BREAKER_TRUELOOP_MODE": "enforce"})
            self.assertEqual(res.returncode, 0)
            self.assertEqual(res.stdout, "")

    def test_true_loop_overlapping_reads_3rd_denies(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            t_path = Path(tmpdir) / "transcript.jsonl"
            self.write_jsonl(t_path, [
                {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "overlap"},
                {"step_index": 1, "source": "MODEL", "type": "PLANNER_RESPONSE", "tool_calls": [
                    {"name": "read_file", "args": {"Path": "/tmp/source.py", "StartLine": 1, "EndLine": 50}}
                ]},
                {"step_index": 2, "source": "MODEL", "type": "PLANNER_RESPONSE", "tool_calls": [
                    {"name": "read_file", "args": {"Path": "/tmp/source.py", "StartLine": 10, "EndLine": 50}}
                ]},
            ])
            payload = {
                "conversationId": "test-overlap-3rd",
                "transcriptPath": str(t_path),
                "stepIdx": 4,
                "toolCall": {
                    "name": "read_file",
                    "args": {"Path": "/tmp/source.py", "StartLine": 10, "EndLine": 50}
                }
            }
            res = self.execute_breaker(payload, env={"BREAKER_TRUELOOP_MODE": "enforce", "BREAKER_DUP_MODE": "off"})
            self.assertEqual(res.returncode, 0)
            data = json.loads(res.stdout)
            self.assertEqual(data.get("decision"), "deny")
            self.assertIn("CIRCUIT BREAKER (True-Loop Tripwire)", data.get("reason", ""))
            self.assertIn("3rd overlapping read of /tmp/source.py", data.get("reason", ""))

    def test_true_loop_byte_offset_pagination_allows_distinct_offsets_and_blocks_same_offset(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            t_path = Path(tmpdir) / "transcript.jsonl"
            self.write_jsonl(t_path, [
                {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "paginate huge line"},
                {"step_index": 1, "source": "MODEL", "type": "PLANNER_RESPONSE", "tool_calls": [
                    {"name": "read_file", "args": {"Path": "/tmp/huge.json", "StartLine": 1, "EndLine": 700}}
                ]},
                {"step_index": 2, "source": "MODEL", "type": "PLANNER_RESPONSE", "tool_calls": [
                    {"name": "read_file", "args": {"Path": "/tmp/huge.json", "StartLine": 1, "EndLine": 700, "ByteOffset": 46080}}
                ]},
            ])
            payload_distinct = {
                "conversationId": "test-byte-offset-pagination",
                "transcriptPath": str(t_path),
                "stepIdx": 4,
                "toolCall": {
                    "name": "read_file",
                    "args": {"Path": "/tmp/huge.json", "StartLine": 1, "EndLine": 700, "ByteOffset": 92160}
                }
            }
            res_distinct = self.execute_breaker(payload_distinct, env={"BREAKER_TRUELOOP_MODE": "enforce", "BREAKER_DUP_MODE": "enforce"})
            self.assertEqual(res_distinct.returncode, 0)
            self.assertEqual(res_distinct.stdout, "")

            t_same_path = Path(tmpdir) / "transcript_same_offset.jsonl"
            self.write_jsonl(t_same_path, [
                {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "repeat same offset"},
                {"step_index": 1, "source": "MODEL", "type": "PLANNER_RESPONSE", "tool_calls": [
                    {"name": "read_file", "args": {"Path": "/tmp/huge.json", "StartLine": 1, "EndLine": 700, "ByteOffset": 46080}}
                ]},
                {"step_index": 2, "source": "MODEL", "type": "PLANNER_RESPONSE", "tool_calls": [
                    {"name": "read_file", "args": {"Path": "/tmp/huge.json", "StartLine": 10, "EndLine": 700, "ByteOffset": 46080}}
                ]},
            ])
            payload_same = {
                "conversationId": "test-byte-offset-same",
                "transcriptPath": str(t_same_path),
                "stepIdx": 4,
                "toolCall": {
                    "name": "read_file",
                    "args": {"Path": "/tmp/huge.json", "StartLine": 10, "EndLine": 700, "ByteOffset": 46080}
                }
            }
            res_same = self.execute_breaker(payload_same, env={"BREAKER_TRUELOOP_MODE": "enforce", "BREAKER_DUP_MODE": "off"})
            self.assertEqual(res_same.returncode, 0)
            data_same = json.loads(res_same.stdout)
            self.assertEqual(data_same.get("decision"), "deny")
            self.assertIn("CIRCUIT BREAKER (True-Loop Tripwire)", data_same.get("reason", ""))

    def test_true_loop_edit_resets_overlapping_reads(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            t_path = Path(tmpdir) / "transcript.jsonl"
            self.write_jsonl(t_path, [
                {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "overlap reset"},
                {"step_index": 1, "source": "MODEL", "type": "PLANNER_RESPONSE", "tool_calls": [
                    {"name": "read_file", "args": {"Path": "/tmp/source.py", "StartLine": 1, "EndLine": 50}}
                ]},
                {"step_index": 2, "source": "MODEL", "type": "PLANNER_RESPONSE", "tool_calls": [
                    {"name": "read_file", "args": {"Path": "/tmp/source.py", "StartLine": 10, "EndLine": 50}}
                ]},
                {"step_index": 3, "source": "MODEL", "type": "PLANNER_RESPONSE", "tool_calls": [
                    {"name": "edit_file", "args": {"Path": "/tmp/source.py", "Target": "a", "Replacement": "b"}}
                ]},
            ])
            payload = {
                "conversationId": "test-overlap-edit-reset",
                "transcriptPath": str(t_path),
                "stepIdx": 5,
                "toolCall": {
                    "name": "read_file",
                    "args": {"Path": "/tmp/source.py", "StartLine": 10, "EndLine": 50}
                }
            }
            res = self.execute_breaker(payload, env={"BREAKER_TRUELOOP_MODE": "enforce", "BREAKER_DUP_MODE": "off"})
            self.assertEqual(res.returncode, 0)
            self.assertEqual(res.stdout, "")

    def test_true_loop_same_command_3rd_denies(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            t_path = Path(tmpdir) / "transcript.jsonl"
            self.write_jsonl(t_path, [
                {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "run same cmd"},
                {"step_index": 1, "source": "MODEL", "type": "PLANNER_RESPONSE", "tool_calls": [
                    {"name": "run_command", "args": {"CommandLine": "git status"}}
                ]},
                {"step_index": 2, "source": "SYSTEM", "type": "GENERIC", "content": "clean"},
                {"step_index": 3, "source": "MODEL", "type": "PLANNER_RESPONSE", "tool_calls": [
                    {"name": "run_command", "args": {"CommandLine": "git   status"}}
                ]},
                {"step_index": 4, "source": "SYSTEM", "type": "GENERIC", "content": "clean"},
            ])
            payload = {
                "conversationId": "test-cmd-loop",
                "transcriptPath": str(t_path),
                "stepIdx": 5,
                "toolCall": {
                    "name": "run_command",
                    "args": {"CommandLine": "git status"}
                }
            }
            res = self.execute_breaker(payload, env={"BREAKER_TRUELOOP_MODE": "enforce", "BREAKER_DUP_MODE": "off"})
            self.assertEqual(res.returncode, 0)
            data = json.loads(res.stdout)
            self.assertEqual(data.get("decision"), "deny")
            self.assertIn("CIRCUIT BREAKER (True-Loop Tripwire)", data.get("reason", ""))
            self.assertIn("3rd execution of 'git status'", data.get("reason", ""))

    def test_true_loop_same_command_after_edit_allows(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            t_path = Path(tmpdir) / "transcript.jsonl"
            self.write_jsonl(t_path, [
                {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "run cmd edit"},
                {"step_index": 1, "source": "MODEL", "type": "PLANNER_RESPONSE", "tool_calls": [
                    {"name": "run_command", "args": {"CommandLine": "git status"}}
                ]},
                {"step_index": 2, "source": "MODEL", "type": "PLANNER_RESPONSE", "tool_calls": [
                    {"name": "run_command", "args": {"CommandLine": "git status"}}
                ]},
                {"step_index": 3, "source": "MODEL", "type": "PLANNER_RESPONSE", "tool_calls": [
                    {"name": "edit_file", "args": {"Path": "/tmp/foo.py", "Target": "x", "Replacement": "y"}}
                ]},
            ])
            payload = {
                "conversationId": "test-cmd-edit-reset",
                "transcriptPath": str(t_path),
                "stepIdx": 5,
                "toolCall": {
                    "name": "run_command",
                    "args": {"CommandLine": "git status"}
                }
            }
            res = self.execute_breaker(payload, env={"BREAKER_TRUELOOP_MODE": "enforce", "BREAKER_DUP_MODE": "off"})
            self.assertEqual(res.returncode, 0)
            self.assertEqual(res.stdout, "")

    def test_true_loop_edits_and_manage_task_allow(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            t_path = Path(tmpdir) / "transcript.jsonl"
            steps = [{"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "edits and tasks"}]
            for i in range(10):
                steps.append({
                    "step_index": i + 1, "source": "MODEL", "type": "PLANNER_RESPONSE",
                    "tool_calls": [
                        {"name": "manage_task", "args": {"Action": "list"}}
                    ]
                })
            self.write_jsonl(t_path, steps)
            payload = {
                "conversationId": "test-manage-task",
                "transcriptPath": str(t_path),
                "stepIdx": 12,
                "toolCall": {
                    "name": "manage_task",
                    "args": {"Action": "list"}
                }
            }
            res = self.execute_breaker(payload, env={"BREAKER_TRUELOOP_MODE": "enforce", "BREAKER_DUP_MODE": "off"})
            self.assertEqual(res.returncode, 0)
            self.assertEqual(res.stdout, "")

    def test_true_loop_different_grep_patterns_allow(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            t_path = Path(tmpdir) / "transcript.jsonl"
            self.write_jsonl(t_path, [
                {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "grep patterns"},
                {"step_index": 1, "source": "MODEL", "type": "PLANNER_RESPONSE", "tool_calls": [
                    {"name": "run_command", "args": {"CommandLine": "grep -rn 'pattern_one' /repo"}}
                ]},
                {"step_index": 2, "source": "MODEL", "type": "PLANNER_RESPONSE", "tool_calls": [
                    {"name": "run_command", "args": {"CommandLine": "grep -rn 'pattern_two' /repo"}}
                ]},
            ])
            payload = {
                "conversationId": "test-grep-diff",
                "transcriptPath": str(t_path),
                "stepIdx": 4,
                "toolCall": {
                    "name": "run_command",
                    "args": {"CommandLine": "grep -rn 'pattern_three' /repo"}
                }
            }
            res = self.execute_breaker(payload, env={"BREAKER_TRUELOOP_MODE": "enforce"})
            self.assertEqual(res.returncode, 0)
            self.assertEqual(res.stdout, "")

    def test_true_loop_test_runner_excluded(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            t_path = Path(tmpdir) / "transcript.jsonl"
            self.write_jsonl(t_path, [
                {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "run tests"},
                {"step_index": 1, "source": "MODEL", "type": "PLANNER_RESPONSE", "tool_calls": [
                    {"name": "run_command", "args": {"CommandLine": "pytest tests/"}}
                ]},
                {"step_index": 2, "source": "MODEL", "type": "PLANNER_RESPONSE", "tool_calls": [
                    {"name": "run_command", "args": {"CommandLine": "pytest tests/"}}
                ]},
            ])
            payload = {
                "conversationId": "test-runner-excluded",
                "transcriptPath": str(t_path),
                "stepIdx": 4,
                "toolCall": {
                    "name": "run_command",
                    "args": {"CommandLine": "pytest tests/"}
                }
            }
            res = self.execute_breaker(payload, env={"BREAKER_TRUELOOP_MODE": "enforce", "BREAKER_DUP_MODE": "off"})
            self.assertEqual(res.returncode, 0)
            self.assertEqual(res.stdout, "")

    def test_true_loop_default_enforce_mode_denies_and_log_override_allows(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            t_path = Path(tmpdir) / "transcript.jsonl"
            log_path = Path(tmpdir) / "breaker.jsonl"
            self.write_jsonl(t_path, [
                {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "overlap default mode"},
                {"step_index": 1, "source": "MODEL", "type": "PLANNER_RESPONSE", "tool_calls": [
                    {"name": "read_file", "args": {"Path": "/tmp/source.py", "StartLine": 1, "EndLine": 50}}
                ]},
                {"step_index": 2, "source": "MODEL", "type": "PLANNER_RESPONSE", "tool_calls": [
                    {"name": "read_file", "args": {"Path": "/tmp/source.py", "StartLine": 10, "EndLine": 50}}
                ]},
            ])
            payload = {
                "conversationId": "test-overlap-default-mode",
                "transcriptPath": str(t_path),
                "stepIdx": 4,
                "toolCall": {
                    "name": "read_file",
                    "args": {"Path": "/tmp/source.py", "StartLine": 10, "EndLine": 50}
                }
            }
            res = self.execute_breaker(payload, env={"BREAKER_LOG_PATH": str(log_path), "BREAKER_DUP_MODE": "off"})
            self.assertEqual(res.returncode, 0)
            data = json.loads(res.stdout)
            self.assertEqual(data.get("decision"), "deny")
            self.assertTrue(log_path.exists())
            with open(log_path, "r", encoding="utf-8") as f:
                logs = [json.loads(line) for line in f if line.strip()]
            self.assertEqual(len(logs), 1)
            self.assertEqual(logs[0]["rule"], "TRUELOOP")
            self.assertEqual(logs[0]["mode"], "enforce")

            res_log = self.execute_breaker(payload, env={"BREAKER_LOG_PATH": str(log_path), "BREAKER_TRUELOOP_MODE": "log", "BREAKER_DUP_MODE": "off"})
            self.assertEqual(res_log.returncode, 0)
            self.assertEqual(res_log.stdout, "")

    def test_unauthorized_turn_never_triggers_checkpoint_at_45_or_beyond(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            t_path = Path(tmpdir) / "transcript.jsonl"
            steps = [{"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "just some question"}]
            curr = 1
            for i in range(44):
                steps.append({
                    "step_index": curr, "source": "MODEL", "type": "PLANNER_RESPONSE",
                    "tool_calls": [{"name": "run_command", "args": {"CommandLine": f"echo {i}"}}]
                })
                curr += 1
                steps.append({"step_index": curr, "source": "TOOL", "type": "GENERIC", "content": "ok"})
                curr += 1
            self.write_jsonl(t_path, steps)
            payload_45 = {
                "conversationId": "test-no-checkpoint-unauth",
                "transcriptPath": str(t_path),
                "stepIdx": curr,
                "toolCall": {"name": "run_command", "args": {"CommandLine": "echo call_45"}}
            }
            res_45 = self.execute_breaker(payload_45, env={"BREAKER_DUP_MODE": "off"})
            self.assertEqual(res_45.returncode, 0)
            self.assertEqual(res_45.stdout, "")


    def test_default_env_helper_does_not_write_to_real_metrics_file(self):
        real_log = Path.home() / ".gemini" / "metrics" / "breaker.jsonl"
        size_before = real_log.stat().st_size if real_log.exists() else 0
        with tempfile.TemporaryDirectory() as tmpdir:
            t_path = Path(tmpdir) / "transcript.jsonl"
            self.write_jsonl(t_path, [
                {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "review"},
                {"step_index": 1, "source": "MODEL", "type": "PLANNER_RESPONSE", "tool_calls": [
                    {"name": "view_file", "args": {"AbsolutePath": "/tmp/x.rb", "StartLine": 1, "EndLine": 800}}
                ]},
            ])
            payload = {
                "conversationId": "test-no-leak",
                "transcriptPath": str(t_path),
                "stepIdx": 3,
                "toolCall": {
                    "name": "read_file",
                    "args": {"Path": "/tmp/x.rb", "StartLine": 1, "EndLine": 800}
                }
            }
            res = self.execute_breaker(payload)
            self.assertEqual(res.returncode, 0)
        size_after = real_log.stat().st_size if real_log.exists() else 0
        self.assertEqual(size_before, size_after)

    def test_dup_log_mode_multiple_prior_matches_logs_once(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            t_path = Path(tmpdir) / "transcript.jsonl"
            log_path = Path(tmpdir) / "breaker.jsonl"
            self.write_jsonl(t_path, [
                {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "review"},
                {"step_index": 1, "source": "MODEL", "type": "PLANNER_RESPONSE", "tool_calls": [
                    {"name": "view_file", "args": {"AbsolutePath": "/tmp/x.rb", "StartLine": 1, "EndLine": 800}}
                ]},
                {"step_index": 2, "source": "MODEL", "type": "PLANNER_RESPONSE", "tool_calls": [
                    {"name": "view_file", "args": {"AbsolutePath": "/tmp/x.rb", "StartLine": 1, "EndLine": 800}}
                ]},
            ])
            payload = {
                "conversationId": "test-dup-multimatch-log",
                "transcriptPath": str(t_path),
                "stepIdx": 4,
                "toolCall": {
                    "name": "read_file",
                    "args": {"Path": "/tmp/x.rb", "StartLine": 1, "EndLine": 800}
                }
            }
            res = self.execute_breaker(payload, env={"BREAKER_LOG_PATH": str(log_path), "BREAKER_DUP_MODE": "log", "BREAKER_TRUELOOP_MODE": "off"})
            self.assertEqual(res.returncode, 0)
            self.assertEqual(res.stdout, "")
            self.assertTrue(log_path.exists())
            with open(log_path, "r", encoding="utf-8") as f:
                logs = [json.loads(line) for line in f if line.strip()]
            self.assertEqual(len(logs), 1)
            self.assertEqual(logs[0]["rule"], "DUP")

    def test_probe_tripwire_edit_tilde_path_resets(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            t_path = Path(tmpdir) / "transcript.jsonl"
            self.write_jsonl(t_path, [
                {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "probe tilde"},
                {"step_index": 1, "source": "MODEL", "type": "PLANNER_RESPONSE", "tool_calls": [
                    {"name": "run_command", "args": {"CommandLine": "python3 -c \"open('~/.gemini/tmp_probe.txt')\""}}
                ]},
                {"step_index": 2, "source": "MODEL", "type": "PLANNER_RESPONSE", "tool_calls": [
                    {"name": "run_command", "args": {"CommandLine": "python3 -c \"len(open('~/.gemini/tmp_probe.txt').read())\""}}
                ]},
                {"step_index": 3, "source": "MODEL", "type": "PLANNER_RESPONSE", "tool_calls": [
                    {"name": "edit_file", "args": {"Path": os.path.expanduser("~/.gemini/tmp_probe.txt"), "Target": "a", "Replacement": "b"}}
                ]},
            ])
            payload = {
                "conversationId": "test-probe-tilde-reset",
                "transcriptPath": str(t_path),
                "stepIdx": 5,
                "toolCall": {
                    "name": "run_command",
                    "args": {"CommandLine": "python3 -c \"open('~/.gemini/tmp_probe.txt').read()\""}
                }
            }
            res = self.execute_breaker(payload, env={"BREAKER_PROBE_MODE": "enforce", "BREAKER_DUP_MODE": "off", "BREAKER_TRUELOOP_MODE": "off"})
            self.assertEqual(res.returncode, 0)
            self.assertEqual(res.stdout, "")

    def test_subagent_explore_budget_exempts_python_unittest(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            t_path = Path(tmpdir) / "transcript.jsonl"
            subagent_steps = [
                {"step_index": 0, "source": "SYSTEM", "type": "SYSTEM_MESSAGE", "content": "subagent start"}
            ]
            for i in range(25):
                subagent_steps.append({
                    "step_index": i + 1, "source": "MODEL", "type": "PLANNER_RESPONSE",
                    "tool_calls": [{"name": "run_command", "args": {"CommandLine": f"python3 -m unittest test_{i}"}}]
                })
            self.write_jsonl(t_path, subagent_steps)
            payload = {
                "conversationId": "subagent-unittest-explore",
                "transcriptPath": str(t_path),
                "stepIdx": 28,
                "toolCall": {
                    "name": "run_command",
                    "args": {"CommandLine": "python3 -m unittest test_final"}
                }
            }
            res = self.execute_breaker(payload)
            self.assertEqual(res.returncode, 0)
            self.assertEqual(res.stdout, "")

    def test_subagent_strikes_triggers_on_python_unittest(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            t_path = Path(tmpdir) / "transcript.jsonl"
            steps = [
                {"step_index": 0, "source": "SYSTEM", "type": "SYSTEM_MESSAGE", "content": "subagent start"}
            ]
            step_idx = 1
            for _ in range(4):
                steps.append({
                    "step_index": step_idx, "source": "MODEL", "type": "PLANNER_RESPONSE",
                    "tool_calls": [{"name": "run_command", "args": {"CommandLine": "python3 -m unittest test_a"}}]
                })
                step_idx += 1
                steps.append({
                    "step_index": step_idx, "source": "SYSTEM", "type": "GENERIC",
                    "content": "The command exited with code 1."
                })
                step_idx += 1
            self.write_jsonl(t_path, steps)
            payload = {
                "conversationId": "subagent-strikes-unittest",
                "transcriptPath": str(t_path),
                "stepIdx": step_idx + 1,
                "toolCall": {
                    "name": "run_command",
                    "args": {"CommandLine": "python3 -m unittest test_a"}
                }
            }
            res = self.execute_breaker(payload)
            self.assertEqual(res.returncode, 0)
            data = json.loads(res.stdout)
            self.assertEqual(data.get("decision"), "deny")
            self.assertIn("CIRCUIT BREAKER (4-Strike Test-Fix Escalation)", data.get("reason", ""))

    def test_dup_allows_identical_test_runner(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            t_path = Path(tmpdir) / "transcript.jsonl"
            self.write_jsonl(t_path, [
                {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "run tests"},
                {"step_index": 1, "source": "MODEL", "type": "PLANNER_RESPONSE", "tool_calls": [
                    {"name": "run_command", "args": {"CommandLine": "python3 -m unittest test_x"}}
                ]},
            ])
            payload = {
                "conversationId": "test-dup-test-runner",
                "transcriptPath": str(t_path),
                "stepIdx": 3,
                "toolCall": {
                    "name": "run_command",
                    "args": {"CommandLine": "python3 -m unittest test_x"}
                }
            }
            res = self.execute_breaker(payload)
            self.assertEqual(res.returncode, 0)
            self.assertEqual(res.stdout, "")

    def test_h1_authorized_main_6_edits_allow_7th_denies_enforce_mode(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            t_path = Path(tmpdir) / "transcript.jsonl"
            steps = [
                {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "/goal implement feature"},
            ]
            step_idx = 1
            for i in range(6):
                steps.append({
                    "step_index": step_idx, "source": "MODEL", "type": "PLANNER_RESPONSE",
                    "tool_calls": [{"name": "edit_file", "args": {"Path": f"/repo/file_{i}.py", "Target": "a", "Replacement": "b"}}]
                })
                step_idx += 2
            self.write_jsonl(t_path, steps)

            payload_6th = {
                "conversationId": "test-h1-main",
                "transcriptPath": str(t_path),
                "stepIdx": step_idx - 1,
                "toolCall": {"name": "edit_file", "args": {"Path": "/repo/file_5.py", "Target": "a", "Replacement": "b"}}
            }
            res_6th = self.execute_breaker(payload_6th, env={"BREAKER_H1_MODE": "enforce", "BREAKER_MAIN_EDIT_MAX": "6"})
            self.assertEqual(res_6th.returncode, 0)
            self.assertEqual(res_6th.stdout, "")

            payload_7th = {
                "conversationId": "test-h1-main",
                "transcriptPath": str(t_path),
                "stepIdx": step_idx + 1,
                "toolCall": {"name": "write_file", "args": {"Path": "/repo/file_6.py", "Content": "code"}}
            }
            res_7th = self.execute_breaker(payload_7th, env={"BREAKER_H1_MODE": "enforce", "BREAKER_MAIN_EDIT_MAX": "6"})
            self.assertEqual(res_7th.returncode, 0)
            data_7th = json.loads(res_7th.stdout)
            self.assertEqual(data_7th.get("decision"), "deny")
            self.assertIn("CIRCUIT BREAKER (Main-Session Code-Edit Cap)", data_7th.get("reason", ""))
            self.assertIn("send this to an implementation helper agent via swarm", data_7th.get("reason", "").lower())
            self.assertIn("6/6", data_7th.get("reason", ""))

    def test_h1_default_enforce_mode_denies_and_log_override_allows(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            t_path = Path(tmpdir) / "transcript.jsonl"
            log_path = Path(tmpdir) / "breaker.jsonl"
            steps = [
                {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "/goal implement feature"},
            ]
            step_idx = 1
            for i in range(6):
                steps.append({
                    "step_index": step_idx, "source": "MODEL", "type": "PLANNER_RESPONSE",
                    "tool_calls": [{"name": "write_to_file", "args": {"TargetFile": f"/repo/code_{i}.go", "CodeContent": "package main"}}]
                })
                step_idx += 2
            self.write_jsonl(t_path, steps)

            payload_7th = {
                "conversationId": "test-h1-default",
                "transcriptPath": str(t_path),
                "stepIdx": step_idx + 1,
                "toolCall": {"name": "replace_file_content", "args": {"TargetFile": "/repo/code_6.go", "TargetContent": "a", "ReplacementContent": "b"}}
            }
            res_7th = self.execute_breaker(payload_7th, env={"BREAKER_MAIN_EDIT_MAX": "6", "BREAKER_LOG_PATH": str(log_path)})
            self.assertEqual(res_7th.returncode, 0)
            data_7th = json.loads(res_7th.stdout)
            self.assertEqual(data_7th.get("decision"), "deny")
            self.assertTrue(log_path.exists())
            with open(log_path, "r", encoding="utf-8") as f:
                logs = [json.loads(line) for line in f if line.strip()]
            h1_logs = [entry for entry in logs if entry.get("rule") == "H1"]
            self.assertEqual(len(h1_logs), 1)
            self.assertEqual(h1_logs[0]["mode"], "enforce")
            self.assertEqual(h1_logs[0]["conversation_id"], "test-h1-default")

            res_log = self.execute_breaker(payload_7th, env={"BREAKER_MAIN_EDIT_MAX": "6", "BREAKER_H1_MODE": "log", "BREAKER_LOG_PATH": str(log_path)})
            self.assertEqual(res_log.returncode, 0)
            self.assertEqual(res_log.stdout, "")

    def test_h1_md_edits_never_count(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            t_path = Path(tmpdir) / "transcript.jsonl"
            steps = [
                {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "/goal write docs"},
            ]
            step_idx = 1
            for i in range(10):
                steps.append({
                    "step_index": step_idx, "source": "MODEL", "type": "PLANNER_RESPONSE",
                    "tool_calls": [{"name": "write_file", "args": {"Path": f"/repo/doc_{i}.md", "Content": "# doc"}}]
                })
                step_idx += 2
            self.write_jsonl(t_path, steps)

            payload = {
                "conversationId": "test-h1-md",
                "transcriptPath": str(t_path),
                "stepIdx": step_idx + 1,
                "toolCall": {"name": "write_file", "args": {"Path": "/repo/another.md", "Content": "# doc"}}
            }
            res = self.execute_breaker(payload, env={"BREAKER_H1_MODE": "enforce", "BREAKER_MAIN_EDIT_MAX": "6"})
            self.assertEqual(res.returncode, 0)
            self.assertEqual(res.stdout, "")

    def test_h1_invoke_subagent_resets_count(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            t_path = Path(tmpdir) / "transcript.jsonl"
            steps = [
                {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "/goal implement stream"},
            ]
            step_idx = 1
            for i in range(6):
                steps.append({
                    "step_index": step_idx, "source": "MODEL", "type": "PLANNER_RESPONSE",
                    "tool_calls": [{"name": "edit_file", "args": {"Path": f"/repo/f_{i}.rb", "Target": "1", "Replacement": "2"}}]
                })
                step_idx += 2
            steps.append({
                "step_index": step_idx, "source": "MODEL", "type": "PLANNER_RESPONSE",
                "tool_calls": [{"name": "invoke_subagent", "args": {"TypeName": "research", "Role": "tester", "Prompt": "run tests"}}]
            })
            step_idx += 2
            for i in range(5):
                steps.append({
                    "step_index": step_idx, "source": "MODEL", "type": "PLANNER_RESPONSE",
                    "tool_calls": [{"name": "edit_file", "args": {"Path": f"/repo/after_{i}.rb", "Target": "1", "Replacement": "2"}}]
                })
                step_idx += 2
            self.write_jsonl(t_path, steps)

            payload_6th = {
                "conversationId": "test-h1-reset",
                "transcriptPath": str(t_path),
                "stepIdx": step_idx + 1,
                "toolCall": {"name": "edit_file", "args": {"Path": "/repo/after_5.rb", "Target": "1", "Replacement": "2"}}
            }
            res_6th = self.execute_breaker(payload_6th, env={"BREAKER_H1_MODE": "enforce", "BREAKER_MAIN_EDIT_MAX": "6"})
            self.assertEqual(res_6th.returncode, 0)
            self.assertEqual(res_6th.stdout, "")

            steps.append({
                "step_index": step_idx + 1, "source": "MODEL", "type": "PLANNER_RESPONSE",
                "tool_calls": [{"name": "edit_file", "args": {"Path": "/repo/after_5.rb", "Target": "1", "Replacement": "2"}}]
            })
            self.write_jsonl(t_path, steps)

            payload_7th = {
                "conversationId": "test-h1-reset",
                "transcriptPath": str(t_path),
                "stepIdx": step_idx + 3,
                "toolCall": {"name": "edit_file", "args": {"Path": "/repo/after_6.rb", "Target": "1", "Replacement": "2"}}
            }
            res_7th = self.execute_breaker(payload_7th, env={"BREAKER_H1_MODE": "enforce", "BREAKER_MAIN_EDIT_MAX": "6"})
            self.assertEqual(res_7th.returncode, 0)
            data_7th = json.loads(res_7th.stdout)
            self.assertEqual(data_7th.get("decision"), "deny")
            self.assertIn("CIRCUIT BREAKER (Main-Session Code-Edit Cap)", data_7th.get("reason", ""))

    def test_h1_unauthorized_turn_no_h1(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            t_path = Path(tmpdir) / "transcript.jsonl"
            steps = [
                {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "can you fix this error?"},
            ]
            step_idx = 1
            for i in range(10):
                steps.append({
                    "step_index": step_idx, "source": "MODEL", "type": "PLANNER_RESPONSE",
                    "tool_calls": [{"name": "edit_file", "args": {"Path": f"/repo/code_{i}.py", "Target": "x", "Replacement": "y"}}]
                })
                step_idx += 2
            self.write_jsonl(t_path, steps)

            payload = {
                "conversationId": "test-h1-unauth",
                "transcriptPath": str(t_path),
                "stepIdx": step_idx + 1,
                "toolCall": {"name": "edit_file", "args": {"Path": "/repo/code_11.py", "Target": "x", "Replacement": "y"}}
            }
            res = self.execute_breaker(payload, env={"BREAKER_H1_MODE": "enforce", "BREAKER_MAIN_EDIT_MAX": "6"})
            self.assertEqual(res.returncode, 0)
            self.assertEqual(res.stdout, "")

    def test_h1_disabled_when_max_zero(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            t_path = Path(tmpdir) / "transcript.jsonl"
            steps = [
                {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "/goal build"},
            ]
            step_idx = 1
            for i in range(10):
                steps.append({
                    "step_index": step_idx, "source": "MODEL", "type": "PLANNER_RESPONSE",
                    "tool_calls": [{"name": "edit_file", "args": {"Path": f"/repo/code_{i}.py", "Target": "x", "Replacement": "y"}}]
                })
                step_idx += 2
            self.write_jsonl(t_path, steps)

            payload = {
                "conversationId": "test-h1-disabled",
                "transcriptPath": str(t_path),
                "stepIdx": step_idx + 1,
                "toolCall": {"name": "edit_file", "args": {"Path": "/repo/code_11.py", "Target": "x", "Replacement": "y"}}
            }
            res = self.execute_breaker(payload, env={"BREAKER_H1_MODE": "enforce", "BREAKER_MAIN_EDIT_MAX": "0"})
            self.assertEqual(res.returncode, 0)
            self.assertEqual(res.stdout, "")

    def test_h2_helper_step_cap(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            t_path = Path(tmpdir) / "transcript.jsonl"
            steps = [
                {"step_index": 0, "source": "SYSTEM", "type": "SYSTEM_MESSAGE", "content": "subagent start"}
            ]
            step_idx = 1
            for i in range(129):
                steps.append({
                    "step_index": step_idx, "source": "MODEL", "type": "PLANNER_RESPONSE",
                    "tool_calls": [{"name": "run_command", "args": {"CommandLine": f"pytest test_{i}.py"}}]
                })
                step_idx += 2
            self.write_jsonl(t_path, steps)

            payload_129 = {
                "conversationId": "test-h2-helper",
                "transcriptPath": str(t_path),
                "stepIdx": step_idx + 1,
                "toolCall": {"name": "run_command", "args": {"CommandLine": "pytest test_run.py"}}
            }
            res_129 = self.execute_breaker(payload_129, env={"BREAKER_H2_MODE": "enforce", "BREAKER_SUBAGENT_STEP_MAX": "130"})
            self.assertEqual(res_129.returncode, 0)
            self.assertEqual(res_129.stdout, "")

            steps.append({
                "step_index": step_idx, "source": "MODEL", "type": "PLANNER_RESPONSE",
                "tool_calls": [{"name": "run_command", "args": {"CommandLine": "pytest test_129.py"}}]
            })
            step_idx += 2
            self.write_jsonl(t_path, steps)

            payload_130_cmd = {
                "conversationId": "test-h2-helper",
                "transcriptPath": str(t_path),
                "stepIdx": step_idx + 1,
                "toolCall": {"name": "run_command", "args": {"CommandLine": "pytest"}}
            }
            res_130_cmd = self.execute_breaker(payload_130_cmd, env={"BREAKER_H2_MODE": "enforce", "BREAKER_SUBAGENT_STEP_MAX": "130"})
            self.assertEqual(res_130_cmd.returncode, 0)
            data_130 = json.loads(res_130_cmd.stdout)
            self.assertEqual(data_130.get("decision"), "deny")
            self.assertIn("130/130 planner turns used: write your 5-section handoff and return via send_message", data_130.get("reason", ""))

            payload_130_send = {
                "conversationId": "test-h2-helper",
                "transcriptPath": str(t_path),
                "stepIdx": step_idx + 1,
                "toolCall": {"name": "send_message", "args": {"Recipient": "parent", "Message": "done"}}
            }
            res_130_send = self.execute_breaker(payload_130_send, env={"BREAKER_H2_MODE": "enforce", "BREAKER_SUBAGENT_STEP_MAX": "130"})
            self.assertEqual(res_130_send.returncode, 0)
            self.assertEqual(res_130_send.stdout, "")

            payload_130_handoff = {
                "conversationId": "test-h2-helper",
                "transcriptPath": str(t_path),
                "stepIdx": step_idx + 1,
                "toolCall": {"name": "write_file", "args": {"Path": "/tmp/subagent-handoff.md", "Content": "# handoff"}}
            }
            res_130_handoff = self.execute_breaker(payload_130_handoff, env={"BREAKER_H2_MODE": "enforce", "BREAKER_SUBAGENT_STEP_MAX": "130"})
            self.assertEqual(res_130_handoff.returncode, 0)
            self.assertEqual(res_130_handoff.stdout, "")

            payload_130_brain = {
                "conversationId": "test-h2-helper",
                "transcriptPath": str(t_path),
                "stepIdx": step_idx + 1,
                "toolCall": {"name": "write_file", "args": {"Path": "/brain/session/notes.md", "Content": "# notes"}}
            }
            res_130_brain = self.execute_breaker(payload_130_brain, env={"BREAKER_H2_MODE": "enforce", "BREAKER_SUBAGENT_STEP_MAX": "130"})
            self.assertEqual(res_130_brain.returncode, 0)
            self.assertEqual(res_130_brain.stdout, "")

    def test_h2_parallel_reads_count_as_one_step(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            t_path = Path(tmpdir) / "transcript.jsonl"
            steps = [
                {"step_index": 0, "source": "SYSTEM", "type": "SYSTEM_MESSAGE", "content": "subagent start"},
                {
                    "step_index": 1, "source": "MODEL", "type": "PLANNER_RESPONSE",
                    "tool_calls": [{"name": "read_file", "args": {"Path": f"/tmp/f_{i}.txt"}} for i in range(8)]
                }
            ]
            self.write_jsonl(t_path, steps)
            payload = {
                "conversationId": "test-h2-parallel",
                "transcriptPath": str(t_path),
                "stepIdx": 3,
                "toolCall": {"name": "run_command", "args": {"CommandLine": "ls"}}
            }
            res = self.execute_breaker(payload, env={"BREAKER_H2_MODE": "enforce", "BREAKER_SUBAGENT_STEP_MAX": "2"})
            self.assertEqual(res.returncode, 0)
            self.assertEqual(res.stdout, "")

    def test_h2_default_enforce_mode_denies_and_log_override_allows(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            t_path = Path(tmpdir) / "transcript.jsonl"
            log_path = Path(tmpdir) / "breaker.jsonl"
            steps = [
                {"step_index": 0, "source": "SYSTEM", "type": "SYSTEM_MESSAGE", "content": "subagent start"}
            ]
            for i in range(130):
                steps.append({
                    "step_index": i + 1, "source": "MODEL", "type": "PLANNER_RESPONSE",
                    "tool_calls": [{"name": "run_command", "args": {"CommandLine": f"pytest test_{i}.py"}}]
                })
            self.write_jsonl(t_path, steps)

            payload = {
                "conversationId": "test-h2-default",
                "transcriptPath": str(t_path),
                "stepIdx": 132,
                "toolCall": {"name": "run_command", "args": {"CommandLine": "pytest test_final.py"}}
            }
            res = self.execute_breaker(payload, env={"BREAKER_SUBAGENT_STEP_MAX": "130", "BREAKER_LOG_PATH": str(log_path)})
            self.assertEqual(res.returncode, 0)
            data = json.loads(res.stdout)
            self.assertEqual(data.get("decision"), "deny")
            self.assertTrue(log_path.exists())
            with open(log_path, "r", encoding="utf-8") as f:
                logs = [json.loads(line) for line in f if line.strip()]
            h2_logs = [entry for entry in logs if entry.get("rule") == "H2"]
            self.assertEqual(len(h2_logs), 1)
            self.assertEqual(h2_logs[0]["mode"], "enforce")

            res_log = self.execute_breaker(payload, env={"BREAKER_SUBAGENT_STEP_MAX": "130", "BREAKER_H2_MODE": "log", "BREAKER_LOG_PATH": str(log_path)})
            self.assertEqual(res_log.returncode, 0)
            self.assertEqual(res_log.stdout, "")

    def test_h2_disabled_when_max_zero(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            t_path = Path(tmpdir) / "transcript.jsonl"
            steps = [
                {"step_index": 0, "source": "SYSTEM", "type": "SYSTEM_MESSAGE", "content": "subagent start"}
            ]
            for i in range(130):
                steps.append({
                    "step_index": i + 1, "source": "MODEL", "type": "PLANNER_RESPONSE",
                    "tool_calls": [{"name": "run_command", "args": {"CommandLine": f"pytest test_{i}.py"}}]
                })
            self.write_jsonl(t_path, steps)

            payload = {
                "conversationId": "test-h2-disabled",
                "transcriptPath": str(t_path),
                "stepIdx": 132,
                "toolCall": {"name": "run_command", "args": {"CommandLine": "pytest test_final.py"}}
            }
            res = self.execute_breaker(payload, env={"BREAKER_H2_MODE": "enforce", "BREAKER_SUBAGENT_STEP_MAX": "0"})
            self.assertEqual(res.returncode, 0)
            self.assertEqual(res.stdout, "")

    def test_baton_104k_allows(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            t_path = Path(tmpdir) / "transcript.jsonl"
            t_full_path = Path(tmpdir) / "transcript_full.jsonl"
            padding = "a" * 1235000
            steps = [
                {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "do task"},
                {"step_index": 1, "source": "MODEL", "type": "PLANNER_RESPONSE", "content": padding, "tool_calls": [{"name": "run_command", "args": {"CommandLine": "ls"}}]},
            ]
            self.write_jsonl(t_path, steps)
            self.write_jsonl(t_full_path, steps)

            payload = {
                "conversationId": "test-baton-104k",
                "transcriptPath": str(t_path),
                "stepIdx": 3,
                "toolCall": {"name": "run_command", "args": {"CommandLine": "pwd"}}
            }
            res = self.execute_breaker(payload, env={"BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir})
            self.assertEqual(res.returncode, 0)
            self.assertEqual(res.stdout, "")

    def test_baton_105k_warn_unauthorized_then_retry_at_110k_allows(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            t_path = Path(tmpdir) / "transcript.jsonl"
            t_full_path = Path(tmpdir) / "transcript_full.jsonl"
            padding = "a" * 1248000
            steps = [
                {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "unauth question"},
                {"step_index": 1, "source": "MODEL", "type": "PLANNER_RESPONSE", "content": padding, "tool_calls": [{"name": "run_command", "args": {"CommandLine": "echo 1"}}]},
            ]
            self.write_jsonl(t_path, steps)
            self.write_jsonl(t_full_path, steps)

            payload_warn = {
                "conversationId": "test-baton-warn",
                "transcriptPath": str(t_path),
                "stepIdx": 3,
                "toolCall": {"name": "run_command", "args": {"CommandLine": "echo 2"}}
            }
            res_warn = self.execute_breaker(payload_warn, env={"BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir})
            self.assertEqual(res_warn.returncode, 0)
            data_warn = json.loads(res_warn.stdout)
            self.assertEqual(data_warn.get("decision"), "deny")
            self.assertIn("CIRCUIT BREAKER (Baton Warn)", data_warn.get("reason", ""))

            state_file = Path(tmpdir) / "baton-test-baton-warn.json"
            self.assertTrue(state_file.exists())
            with open(state_file, "r") as f:
                state_data = json.load(f)
            self.assertIsNotNone(state_data.get("warned_at_estimate"))

            steps[1]["content"] = "a" * 1280000
            self.write_jsonl(t_path, steps)
            self.write_jsonl(t_full_path, steps)

            payload_retry = {
                "conversationId": "test-baton-warn",
                "transcriptPath": str(t_path),
                "stepIdx": 4,
                "toolCall": {"name": "run_command", "args": {"CommandLine": "echo 3"}}
            }
            res_retry = self.execute_breaker(payload_retry, env={"BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir})
            self.assertEqual(res_retry.returncode, 0)
            self.assertEqual(res_retry.stdout, "")

    def test_baton_130k_blocks_run_command_and_invoke_subagent(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            t_path = Path(tmpdir) / "transcript.jsonl"
            t_full_path = Path(tmpdir) / "transcript_full.jsonl"
            padding = "a" * 1420000
            steps = [
                {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "do work"},
                {"step_index": 1, "source": "MODEL", "type": "PLANNER_RESPONSE", "content": padding, "tool_calls": [{"name": "run_command", "args": {"CommandLine": "ls"}}]},
            ]
            self.write_jsonl(t_path, steps)
            self.write_jsonl(t_full_path, steps)

            payload_cmd = {
                "conversationId": "test-baton-block",
                "transcriptPath": str(t_path),
                "stepIdx": 3,
                "toolCall": {"name": "run_command", "args": {"CommandLine": "pwd"}}
            }
            res_cmd = self.execute_breaker(payload_cmd, env={"BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir})
            self.assertEqual(res_cmd.returncode, 0)
            data_cmd = json.loads(res_cmd.stdout)
            self.assertEqual(data_cmd.get("decision"), "deny")
            self.assertIn("CIRCUIT BREAKER (Baton Block)", data_cmd.get("reason", ""))
            self.assertIn('swarm(action="add", name="orch-next", model="gemini-4-neon-high", workspace="inherit")', data_cmd.get("reason", ""))

            payload_sub = {
                "conversationId": "test-baton-block",
                "transcriptPath": str(t_path),
                "stepIdx": 4,
                "toolCall": {"name": "invoke_subagent", "args": {"TypeName": "browser", "Prompt": "help"}}
            }
            res_sub = self.execute_breaker(payload_sub, env={"BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir})
            self.assertEqual(res_sub.returncode, 0)
            data_sub = json.loads(res_sub.stdout)
            self.assertEqual(data_sub.get("decision"), "deny")
            self.assertIn("CIRCUIT BREAKER (Baton Block)", data_sub.get("reason", ""))

    def test_baton_130k_allows_active_context_write_and_prism_call_and_active_context_read(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            t_path = Path(tmpdir) / "transcript.jsonl"
            t_full_path = Path(tmpdir) / "transcript_full.jsonl"
            padding = "a" * 1420000
            steps = [
                {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "do work"},
                {"step_index": 1, "source": "MODEL", "type": "PLANNER_RESPONSE", "content": padding, "tool_calls": [{"name": "run_command", "args": {"CommandLine": "ls"}}]},
            ]
            self.write_jsonl(t_path, steps)
            self.write_jsonl(t_full_path, steps)

            payload_write = {
                "conversationId": "test-baton-exempt",
                "transcriptPath": str(t_path),
                "stepIdx": 3,
                "toolCall": {"name": "write_file", "args": {"Path": "/handoffs/2026-10-21-ACTIVE_CONTEXT.md", "Content": "# Context"}}
            }
            res_write = self.execute_breaker(payload_write, env={"BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir})
            self.assertEqual(res_write.returncode, 0)
            self.assertEqual(res_write.stdout, "")

            payload_prism = {
                "conversationId": "test-baton-exempt",
                "transcriptPath": str(t_path),
                "stepIdx": 4,
                "toolCall": {"name": "call_mcp_tool", "args": {"ServerName": "prism", "ToolName": "session_save_handoff", "Arguments": {}}}
            }
            res_prism = self.execute_breaker(payload_prism, env={"BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir})
            self.assertEqual(res_prism.returncode, 0)
            self.assertEqual(res_prism.stdout, "")

            payload_read = {
                "conversationId": "test-baton-exempt",
                "transcriptPath": str(t_path),
                "stepIdx": 5,
                "toolCall": {"name": "read_file", "args": {"Path": "/handoffs/2026-10-21-ACTIVE_CONTEXT.md"}}
            }
            res_read = self.execute_breaker(payload_read, env={"BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir})
            self.assertEqual(res_read.returncode, 0)
            self.assertEqual(res_read.stdout, "")

            payload_view = {
                "conversationId": "test-baton-exempt",
                "transcriptPath": str(t_path),
                "stepIdx": 6,
                "toolCall": {"name": "view_file", "args": {"AbsolutePath": "/handoffs/2026-10-21-ACTIVE_CONTEXT.md"}}
            }
            res_view = self.execute_breaker(payload_view, env={"BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir})
            self.assertEqual(res_view.returncode, 0)
            self.assertEqual(res_view.stdout, "")

    def test_baton_active_context_write_records_handoff_and_unlocks_plus_50k(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            t_path = Path(tmpdir) / "transcript.jsonl"
            t_full_path = Path(tmpdir) / "transcript_full.jsonl"
            padding = "a" * 1420000
            steps = [
                {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "do work"},
                {"step_index": 1, "source": "MODEL", "type": "PLANNER_RESPONSE", "content": padding, "tool_calls": [{"name": "run_command", "args": {"CommandLine": "ls"}}]},
            ]
            self.write_jsonl(t_path, steps)
            self.write_jsonl(t_full_path, steps)

            payload_write = {
                "conversationId": "test-baton-unlock",
                "transcriptPath": str(t_path),
                "stepIdx": 3,
                "toolCall": {"name": "write_to_file", "args": {"TargetFile": "~/.gemini/handoffs/dev/2026-10-21-ACTIVE_CONTEXT.md", "CodeContent": "# Context"}}
            }
            res_write = self.execute_breaker(payload_write, env={"BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir})
            self.assertEqual(res_write.returncode, 0)
            self.assertEqual(res_write.stdout, "")

            state_file = Path(tmpdir) / "baton-test-baton-unlock.json"
            self.assertTrue(state_file.exists())
            with open(state_file, "r") as f:
                state_data = json.load(f)
            handoff_est = state_data.get("handoff_at_estimate")
            self.assertIsNotNone(handoff_est)

            steps[1]["content"] = "a" * int((handoff_est + 40000) * 4)
            self.write_jsonl(t_path, steps)
            self.write_jsonl(t_full_path, steps)

            payload_unlocked = {
                "conversationId": "test-baton-unlock",
                "transcriptPath": str(t_path),
                "stepIdx": 4,
                "toolCall": {"name": "run_command", "args": {"CommandLine": "git status"}}
            }
            res_unlocked = self.execute_breaker(payload_unlocked, env={"BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir})
            self.assertEqual(res_unlocked.returncode, 0)
            self.assertEqual(res_unlocked.stdout, "")

            steps[1]["content"] = "a" * int((handoff_est + 51000) * 4)
            self.write_jsonl(t_path, steps)
            self.write_jsonl(t_full_path, steps)

            payload_reblock = {
                "conversationId": "test-baton-unlock",
                "transcriptPath": str(t_path),
                "stepIdx": 5,
                "toolCall": {"name": "run_command", "args": {"CommandLine": "git status"}}
            }
            res_reblock = self.execute_breaker(payload_reblock, env={"BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir})
            self.assertEqual(res_reblock.returncode, 0)
            data_reblock = json.loads(res_reblock.stdout)
            self.assertEqual(data_reblock.get("decision"), "deny")
            self.assertIn("CIRCUIT BREAKER (Baton Block)", data_reblock.get("reason", ""))

    def test_baton_compaction_checkpoint_resets_estimate(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            t_path = Path(tmpdir) / "transcript.jsonl"
            t_full_path = Path(tmpdir) / "transcript_full.jsonl"
            steps = [
                {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "long task"},
                {"step_index": 1, "source": "MODEL", "type": "PLANNER_RESPONSE", "content": "a" * 1500000, "tool_calls": []},
                {"step_index": 2, "source": "SYSTEM", "type": "CHECKPOINT", "content": "# Resuming from a compaction\n\nState summary..."},
                {"step_index": 3, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "continue"},
                {"step_index": 4, "source": "MODEL", "type": "PLANNER_RESPONSE", "content": "small content", "tool_calls": []},
            ]
            self.write_jsonl(t_path, steps)
            self.write_jsonl(t_full_path, steps)

            payload = {
                "conversationId": "test-baton-compaction",
                "transcriptPath": str(t_path),
                "stepIdx": 6,
                "toolCall": {"name": "run_command", "args": {"CommandLine": "ls"}}
            }
            res = self.execute_breaker(payload, env={"BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir})
            self.assertEqual(res.returncode, 0)
            self.assertEqual(res.stdout, "")

    def test_baton_non_compaction_checkpoint_does_not_reset(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            t_path = Path(tmpdir) / "transcript.jsonl"
            t_full_path = Path(tmpdir) / "transcript_full.jsonl"
            steps = [
                {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "long task"},
                {"step_index": 1, "source": "MODEL", "type": "PLANNER_RESPONSE", "content": "a" * 1420000, "tool_calls": []},
                {"step_index": 2, "source": "SYSTEM", "type": "CHECKPOINT", "content": "{{ CHECKPOINT 0 }}"},
                {"step_index": 3, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "continue"},
                {"step_index": 4, "source": "MODEL", "type": "PLANNER_RESPONSE", "content": "small content", "tool_calls": []},
            ]
            self.write_jsonl(t_path, steps)
            self.write_jsonl(t_full_path, steps)

            payload = {
                "conversationId": "test-baton-no-reset",
                "transcriptPath": str(t_path),
                "stepIdx": 6,
                "toolCall": {"name": "run_command", "args": {"CommandLine": "ls"}}
            }
            res = self.execute_breaker(payload, env={"BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir})
            self.assertEqual(res.returncode, 0)
            data = json.loads(res.stdout)
            self.assertEqual(data.get("decision"), "deny")
            self.assertIn("CIRCUIT BREAKER (Baton Block)", data.get("reason", ""))

    def test_baton_literal_resuming_from_compaction_in_generic_or_thought_does_not_reset(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            t_path = Path(tmpdir) / "transcript.jsonl"
            t_full_path = Path(tmpdir) / "transcript_full.jsonl"
            steps = [
                {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "long task"},
                {"step_index": 1, "source": "MODEL", "type": "PLANNER_RESPONSE", "content": "a" * 1420000, "tool_calls": []},
                {"step_index": 2, "source": "MODEL", "type": "GENERIC", "content": "# Resuming from a compaction in output"},
                {"step_index": 3, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "continue"},
                {"step_index": 4, "source": "MODEL", "type": "PLANNER_RESPONSE", "content": "small content", "tool_calls": []},
            ]
            self.write_jsonl(t_path, steps)
            self.write_jsonl(t_full_path, steps)

            payload = {
                "conversationId": "test-baton-literal-no-reset",
                "transcriptPath": str(t_path),
                "stepIdx": 6,
                "toolCall": {"name": "run_command", "args": {"CommandLine": "ls"}}
            }
            res = self.execute_breaker(payload, env={"BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir})
            self.assertEqual(res.returncode, 0)
            data = json.loads(res.stdout)
            self.assertEqual(data.get("decision"), "deny")
            self.assertIn("CIRCUIT BREAKER (Baton Block)", data.get("reason", ""))

    def test_baton_another_conversation_state_file_does_not_unlock(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            t_path = Path(tmpdir) / "transcript.jsonl"
            t_full_path = Path(tmpdir) / "transcript_full.jsonl"
            steps = [
                {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "long task"},
                {"step_index": 1, "source": "MODEL", "type": "PLANNER_RESPONSE", "content": "a" * 1420000, "tool_calls": []},
            ]
            self.write_jsonl(t_path, steps)
            self.write_jsonl(t_full_path, steps)

            other_state = Path(tmpdir) / "baton-other-conv.json"
            with open(other_state, "w") as f:
                json.dump({"warned_at_estimate": 310000, "handoff_at_estimate": 351000, "segment": 0}, f)

            payload = {
                "conversationId": "current-conv",
                "transcriptPath": str(t_path),
                "stepIdx": 3,
                "toolCall": {"name": "run_command", "args": {"CommandLine": "ls"}}
            }
            res = self.execute_breaker(payload, env={"BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir})
            self.assertEqual(res.returncode, 0)
            data = json.loads(res.stdout)
            self.assertEqual(data.get("decision"), "deny")
            self.assertIn("CIRCUIT BREAKER (Baton Block)", data.get("reason", ""))

    def test_baton_authorized_run_warn_timing(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            t_path = Path(tmpdir) / "transcript.jsonl"
            t_full_path = Path(tmpdir) / "transcript_full.jsonl"
            padding = "a" * 1248000
            steps = [
                {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "/goal do big task"},
                {"step_index": 1, "source": "MODEL", "type": "PLANNER_RESPONSE", "content": padding, "tool_calls": [{"name": "run_command", "args": {"CommandLine": "echo 1"}}]},
            ]
            self.write_jsonl(t_path, steps)
            self.write_jsonl(t_full_path, steps)

            payload_cmd = {
                "conversationId": "test-baton-auth-warn",
                "transcriptPath": str(t_path),
                "stepIdx": 3,
                "toolCall": {"name": "run_command", "args": {"CommandLine": "echo 2"}}
            }
            res_cmd = self.execute_breaker(payload_cmd, env={"BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir})
            self.assertEqual(res_cmd.returncode, 0)
            self.assertEqual(res_cmd.stdout, "")

            payload_sub = {
                "conversationId": "test-baton-auth-warn",
                "transcriptPath": str(t_path),
                "stepIdx": 4,
                "toolCall": {"name": "swarm", "args": {"action": "add", "name": "worker", "model": "gemini-helium-high", "brief": "go"}}
            }
            res_sub = self.execute_breaker(payload_sub, env={"BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir})
            self.assertEqual(res_sub.returncode, 0)
            data_sub = json.loads(res_sub.stdout)
            self.assertEqual(data_sub.get("decision"), "deny")
            self.assertIn("CIRCUIT BREAKER (Baton Warn)", data_sub.get("reason", ""))

            res_retry = self.execute_breaker(payload_sub, env={"BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir})
            self.assertEqual(res_retry.returncode, 0)
            self.assertEqual(res_retry.stdout, "")

            steps.append({
                "step_index": 2, "source": "SYSTEM", "type": "SYSTEM_MESSAGE", "content": "subagent finished"
            })
            self.write_jsonl(t_path, steps)
            self.write_jsonl(t_full_path, steps)

            state_file = Path(tmpdir) / "baton-test-baton-sys-warn.json"
            payload_sys_prev = {
                "conversationId": "test-baton-sys-warn",
                "transcriptPath": str(t_path),
                "stepIdx": 5,
                "toolCall": {"name": "run_command", "args": {"CommandLine": "pwd"}}
            }
            res_sys_prev = self.execute_breaker(payload_sys_prev, env={"BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir})
            self.assertEqual(res_sys_prev.returncode, 0)
            data_sys = json.loads(res_sys_prev.stdout)
            self.assertEqual(data_sys.get("decision"), "deny")
            self.assertIn("CIRCUIT BREAKER (Baton Warn)", data_sys.get("reason", ""))

    def test_baton_helper_agent_exempt(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            t_path = Path(tmpdir) / "transcript.jsonl"
            t_full_path = Path(tmpdir) / "transcript_full.jsonl"
            padding = "a" * 1360000
            steps = [
                {"step_index": 0, "source": "SYSTEM", "type": "SYSTEM_MESSAGE", "content": "helper start"},
                {"step_index": 1, "source": "MODEL", "type": "PLANNER_RESPONSE", "content": padding, "tool_calls": [{"name": "run_command", "args": {"CommandLine": "pytest test_1.py"}}]},
            ]
            self.write_jsonl(t_path, steps)
            self.write_jsonl(t_full_path, steps)

            payload = {
                "conversationId": "test-baton-helper",
                "transcriptPath": str(t_path),
                "stepIdx": 3,
                "toolCall": {"name": "run_command", "args": {"CommandLine": "pytest test_2.py"}}
            }
            res = self.execute_breaker(payload, env={"BREAKER_BATON_MODE": "enforce", "BATON_WARN_TOKENS": "150000", "BREAKER_STATE_DIR": tmpdir})
            self.assertEqual(res.returncode, 0)
            self.assertEqual(res.stdout, "")

            steps[1]["content"] = "a" * 1420000
            self.write_jsonl(t_path, steps)
            self.write_jsonl(t_full_path, steps)
            res_cap = self.execute_breaker(payload, env={"BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir})
            self.assertEqual(res_cap.returncode, 0)
            cap_data = json.loads(res_cap.stdout)
            self.assertEqual(cap_data.get("decision"), "deny")
            self.assertIn("Subagent Context Cap", cap_data.get("reason", ""))
            self.assertNotIn("Baton Warn", cap_data.get("reason", ""))

    def test_performance_under_300ms_on_large_transcript(self):
        large_transcript = os.path.expanduser("~/.gemini/antigravity/brain/a104d6ed-7b67-4464-a0a9-a5ec607b5e51/.system_generated/logs/transcript.jsonl")
        if not os.path.exists(large_transcript):
            return
        import time
        payload = {
            "conversationId": "a104d6ed-7b67-4464-a0a9-a5ec607b5e51",
            "transcriptPath": large_transcript,
            "stepIdx": 1000,
            "toolCall": {"name": "run_command", "args": {"CommandLine": "git status"}}
        }
        t0 = time.perf_counter()
        res = self.execute_breaker(payload)
        t1 = time.perf_counter()
        elapsed = t1 - t0
        self.assertEqual(res.returncode, 0)
        print(f"\n[PERF] 5MB transcript execution time: {elapsed:.4f}s")
        self.assertLess(elapsed, 0.30)

    def test_tool_args_as_string_allows(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            t_path = Path(tmpdir) / "transcript.jsonl"
            self.write_jsonl(t_path, [
                {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "hi"}
            ])
            payload = {
                "conversationId": "test-string-args",
                "transcriptPath": str(t_path),
                "stepIdx": 1,
                "toolCall": {
                    "name": "run_command",
                    "args": "not a dict"
                }
            }
            res = self.execute_breaker(payload)
            self.assertEqual(res.returncode, 0)
            self.assertEqual(res.stdout, "")

    def test_baton_default_enforce_mode_warns_once_then_allows(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            t_path = Path(tmpdir) / "transcript.jsonl"
            t_full_path = Path(tmpdir) / "transcript_full.jsonl"
            padding = "a" * 1248000
            steps = [
                {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "unauth question"},
                {"step_index": 1, "source": "MODEL", "type": "PLANNER_RESPONSE", "content": padding, "tool_calls": [{"name": "run_command", "args": {"CommandLine": "echo 1"}}]},
            ]
            self.write_jsonl(t_path, steps)
            self.write_jsonl(t_full_path, steps)

            payload_1 = {
                "conversationId": "test-baton-enforce-mode",
                "transcriptPath": str(t_path),
                "stepIdx": 3,
                "toolCall": {"name": "run_command", "args": {"CommandLine": "echo 2"}}
            }
            res_1 = self.execute_breaker(payload_1)
            self.assertEqual(res_1.returncode, 0)
            self.assertIn('"decision": "deny"', res_1.stdout)
            self.assertIn("Baton Warn", res_1.stdout)

            log_file = os.path.join(self.test_tmpdir, "breaker.jsonl")
            self.assertTrue(os.path.exists(log_file))
            with open(log_file, "r", encoding="utf-8") as f:
                logs_1 = [json.loads(line) for line in f if line.strip()]
            baton_logs_1 = [entry for entry in logs_1 if entry.get("rule") == "BATON"]
            self.assertEqual(len(baton_logs_1), 1)
            self.assertEqual(baton_logs_1[0]["mode"], "enforce")

            payload_2 = {
                "conversationId": "test-baton-enforce-mode",
                "transcriptPath": str(t_path),
                "stepIdx": 4,
                "toolCall": {"name": "run_command", "args": {"CommandLine": "echo 3"}}
            }
            res_2 = self.execute_breaker(payload_2)
            self.assertEqual(res_2.returncode, 0)
            self.assertEqual(res_2.stdout, "")

            with open(log_file, "r", encoding="utf-8") as f:
                logs_2 = [json.loads(line) for line in f if line.strip()]
            baton_logs_2 = [entry for entry in logs_2 if entry.get("rule") == "BATON"]
            self.assertEqual(len(baton_logs_2), 1)

    def test_explore_budget_disabled_by_default(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            t_path = Path(tmpdir) / "transcript.jsonl"
            subagent_steps = [
                {"step_index": 0, "source": "SYSTEM", "type": "SYSTEM_MESSAGE", "content": "subagent start"}
            ]
            step_idx = 1
            for i in range(99):
                subagent_steps.append({
                    "step_index": step_idx, "source": "MODEL", "type": "PLANNER_RESPONSE",
                    "tool_calls": [{"name": "read_file", "args": {"Path": f"/tmp/source_{i}.rb"}}]
                })
                step_idx += 2
            self.write_jsonl(t_path, subagent_steps)

            payload_99 = {
                "conversationId": "subagent-default-100",
                "transcriptPath": str(t_path),
                "stepIdx": step_idx + 1,
                "toolCall": {"name": "run_command", "args": {"CommandLine": "ls /tmp"}}
            }
            res_99 = self.execute_breaker(payload_99, env={"BREAKER_EXPLORE_MODE": "enforce"})
            self.assertEqual(res_99.returncode, 0)
            self.assertEqual(res_99.stdout, "")

            subagent_steps.append({
                "step_index": step_idx + 1, "source": "MODEL", "type": "PLANNER_RESPONSE",
                "tool_calls": [{"name": "run_command", "args": {"CommandLine": "ls /tmp"}}]
            })
            step_idx += 2
            self.write_jsonl(t_path, subagent_steps)

            payload_100 = {
                "conversationId": "subagent-default-100",
                "transcriptPath": str(t_path),
                "stepIdx": step_idx + 1,
                "toolCall": {"name": "run_command", "args": {"CommandLine": "ls /tmp"}}
            }
            res_100 = self.execute_breaker(payload_100, env={"BREAKER_EXPLORE_MODE": "enforce"})
            self.assertEqual(res_100.returncode, 0)
            self.assertNotIn("Exploration Budget Reached", res_100.stdout)

    def test_r2_trueloop_chunked_walk_allows(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            t_path = Path(tmpdir) / "transcript.jsonl"
            steps = [
                {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "walk"},
                {"step_index": 1, "source": "MODEL", "type": "PLANNER_RESPONSE", "tool_calls": [
                    {"name": "read_file", "args": {"Path": "/tmp/chunk.py", "StartLine": 400, "EndLine": 500}}
                ]},
                {"step_index": 2, "source": "TOOL", "type": "GENERIC", "content": "ok"},
                {"step_index": 3, "source": "MODEL", "type": "PLANNER_RESPONSE", "tool_calls": [
                    {"name": "read_file", "args": {"Path": "/tmp/chunk.py", "StartLine": 300, "EndLine": 400}}
                ]},
                {"step_index": 4, "source": "TOOL", "type": "GENERIC", "content": "ok"},
                {"step_index": 5, "source": "MODEL", "type": "PLANNER_RESPONSE", "tool_calls": [
                    {"name": "read_file", "args": {"Path": "/tmp/chunk.py", "StartLine": 200, "EndLine": 300}}
                ]},
                {"step_index": 6, "source": "TOOL", "type": "GENERIC", "content": "ok"},
            ]
            self.write_jsonl(t_path, steps)
            payload = {
                "conversationId": "test-chunked-walk",
                "transcriptPath": str(t_path),
                "stepIdx": 8,
                "toolCall": {"name": "read_file", "args": {"Path": "/tmp/chunk.py", "StartLine": 110, "EndLine": 199}}
            }
            res = self.execute_breaker(payload, env={"BREAKER_TRUELOOP_MODE": "enforce", "BREAKER_DUP_MODE": "off"})
            self.assertEqual(res.returncode, 0)
            self.assertEqual(res.stdout, "")

    def test_r2_trueloop_small_overlap_allows(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            t_path = Path(tmpdir) / "transcript.jsonl"
            steps = [
                {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "small overlap"},
                {"step_index": 1, "source": "MODEL", "type": "PLANNER_RESPONSE", "tool_calls": [
                    {"name": "read_file", "args": {"Path": "/tmp/source.py", "StartLine": 1, "EndLine": 100}}
                ]},
                {"step_index": 2, "source": "TOOL", "type": "GENERIC", "content": "ok"},
            ]
            self.write_jsonl(t_path, steps)
            payload = {
                "conversationId": "test-small-overlap",
                "transcriptPath": str(t_path),
                "stepIdx": 4,
                "toolCall": {"name": "read_file", "args": {"Path": "/tmp/source.py", "StartLine": 98, "EndLine": 153}}
            }
            res = self.execute_breaker(payload, env={"BREAKER_TRUELOOP_MODE": "enforce", "BREAKER_DUP_MODE": "off"})
            self.assertEqual(res.returncode, 0)
            self.assertEqual(res.stdout, "")

    def test_r2_trueloop_stale_read_outside_window_allows(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            t_path = Path(tmpdir) / "transcript.jsonl"
            steps = [
                {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "window test"},
                {"step_index": 1, "source": "MODEL", "type": "PLANNER_RESPONSE", "tool_calls": [
                    {"name": "read_file", "args": {"Path": "/tmp/source.py", "StartLine": 1, "EndLine": 80}}
                ]},
            ]
            curr = 2
            for i in range(25):
                steps.append({"step_index": curr, "source": "TOOL", "type": "GENERIC", "content": "ok"})
                curr += 1
                steps.append({
                    "step_index": curr, "source": "MODEL", "type": "PLANNER_RESPONSE",
                    "tool_calls": [{"name": "run_command", "args": {"CommandLine": f"echo {i}"}}]
                })
                curr += 1

            self.write_jsonl(t_path, steps)
            payload = {
                "conversationId": "test-window-stale",
                "transcriptPath": str(t_path),
                "stepIdx": curr + 1,
                "toolCall": {"name": "read_file", "args": {"Path": "/tmp/source.py", "StartLine": 45, "EndLine": 77}}
            }
            res = self.execute_breaker(payload, env={"BREAKER_TRUELOOP_MODE": "enforce", "BREAKER_DUP_MODE": "off", "BREAKER_TRUELOOP_WINDOW": "20"})
            self.assertEqual(res.returncode, 0)
            self.assertEqual(res.stdout, "")

    def test_r2_trueloop_three_reads_trigger_on_third(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            t_path = Path(tmpdir) / "transcript.jsonl"
            steps = [
                {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "loop 10-60"},
                {"step_index": 1, "source": "MODEL", "type": "PLANNER_RESPONSE", "tool_calls": [
                    {"name": "read_file", "args": {"Path": "/tmp/source.py", "StartLine": 10, "EndLine": 60}}
                ]},
                {"step_index": 2, "source": "TOOL", "type": "GENERIC", "content": "ok"},
                {"step_index": 3, "source": "MODEL", "type": "PLANNER_RESPONSE", "tool_calls": [
                    {"name": "read_file", "args": {"Path": "/tmp/source.py", "StartLine": 10, "EndLine": 60}}
                ]},
                {"step_index": 4, "source": "TOOL", "type": "GENERIC", "content": "ok"},
            ]
            self.write_jsonl(t_path, steps)
            payload = {
                "conversationId": "test-loop-10-60",
                "transcriptPath": str(t_path),
                "stepIdx": 6,
                "toolCall": {"name": "read_file", "args": {"Path": "/tmp/source.py", "StartLine": 10, "EndLine": 60}}
            }
            res = self.execute_breaker(payload, env={"BREAKER_TRUELOOP_MODE": "enforce", "BREAKER_DUP_MODE": "off"})
            self.assertEqual(res.returncode, 0)
            data = json.loads(res.stdout)
            self.assertEqual(data.get("decision"), "deny")
            self.assertIn("CIRCUIT BREAKER (True-Loop Tripwire)", data.get("reason", ""))

    def test_r2_trueloop_whole_file_then_bounded_reads(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            t_path = Path(tmpdir) / "transcript.jsonl"
            steps = [
                {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "whole file loop"},
                {"step_index": 1, "source": "MODEL", "type": "PLANNER_RESPONSE", "tool_calls": [
                    {"name": "read_file", "args": {"Path": "/tmp/whole.py"}}
                ]},
                {"step_index": 2, "source": "TOOL", "type": "GENERIC", "content": "ok"},
                {"step_index": 3, "source": "MODEL", "type": "PLANNER_RESPONSE", "tool_calls": [
                    {"name": "read_file", "args": {"Path": "/tmp/whole.py", "StartLine": 10, "EndLine": 60}}
                ]},
                {"step_index": 4, "source": "TOOL", "type": "GENERIC", "content": "ok"},
            ]
            self.write_jsonl(t_path, steps)
            payload_2nd = {
                "conversationId": "test-whole-file-bounded",
                "transcriptPath": str(t_path),
                "stepIdx": 6,
                "toolCall": {"name": "read_file", "args": {"Path": "/tmp/whole.py", "StartLine": 20, "EndLine": 50}}
            }
            res_2nd = self.execute_breaker(payload_2nd, env={"BREAKER_TRUELOOP_MODE": "enforce", "BREAKER_DUP_MODE": "off"})
            self.assertEqual(res_2nd.returncode, 0)
            data_2nd = json.loads(res_2nd.stdout)
            self.assertEqual(data_2nd.get("decision"), "deny")
            self.assertIn("CIRCUIT BREAKER (True-Loop Tripwire)", data_2nd.get("reason", ""))

    def test_r3_baton_authorized_warn_at_plus_10k(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            t_path = Path(tmpdir) / "transcript.jsonl"
            t_full_path = Path(tmpdir) / "transcript_full.jsonl"
            padding_112k = "x" * 448000
            steps = [
                {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "lead orchestrator run"},
                {"step_index": 1, "source": "MODEL", "type": "PLANNER_RESPONSE", "content": padding_112k, "tool_calls": [{"name": "run_command", "args": {"CommandLine": "ls"}}]},
                {"step_index": 2, "source": "TOOL", "type": "GENERIC", "content": "ok"},
            ]
            self.write_jsonl(t_path, steps)
            self.write_jsonl(t_full_path, steps)

            payload_112k = {
                "conversationId": "test-baton-r3",
                "transcriptPath": str(t_path),
                "stepIdx": 4,
                "toolCall": {"name": "run_command", "args": {"CommandLine": "echo 1"}}
            }
            res_112k = self.execute_breaker(payload_112k, env={"BREAKER_BATON_MODE": "enforce", "BATON_WARN_TOKENS": "105000", "BREAKER_STATE_DIR": tmpdir})
            self.assertEqual(res_112k.returncode, 0)
            self.assertEqual(res_112k.stdout, "")

            padding_116k = "x" * 464000
            steps[1]["content"] = padding_116k
            self.write_jsonl(t_path, steps)
            self.write_jsonl(t_full_path, steps)

            payload_116k = {
                "conversationId": "test-baton-r3",
                "transcriptPath": str(t_path),
                "stepIdx": 4,
                "toolCall": {"name": "run_command", "args": {"CommandLine": "echo 2"}}
            }
            res_116k = self.execute_breaker(payload_116k, env={"BREAKER_BATON_MODE": "enforce", "BATON_WARN_TOKENS": "105000", "BREAKER_STATE_DIR": tmpdir})
            self.assertEqual(res_116k.returncode, 0)
            data_116k = json.loads(res_116k.stdout)
            self.assertEqual(data_116k.get("decision"), "deny")
            self.assertIn("CIRCUIT BREAKER (Baton Warn)", data_116k.get("reason", ""))

            res_retry = self.execute_breaker(payload_116k, env={"BREAKER_BATON_MODE": "enforce", "BATON_WARN_TOKENS": "105000", "BREAKER_STATE_DIR": tmpdir})
            self.assertEqual(res_retry.returncode, 0)
            self.assertEqual(res_retry.stdout, "")

    def test_r2_trueloop_range_re_read_count_per_range(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            t_path = Path(tmpdir) / "transcript.jsonl"
            steps = [
                {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "analyze code"},
                {"step_index": 1, "source": "MODEL", "type": "PLANNER_RESPONSE", "tool_calls": [
                    {"name": "read_file", "args": {"Path": "/tmp/code.py", "StartLine": 200, "EndLine": 300}}
                ]},
                {"step_index": 2, "source": "TOOL", "type": "GENERIC", "content": "ok"},
                {"step_index": 3, "source": "MODEL", "type": "PLANNER_RESPONSE", "tool_calls": [
                    {"name": "read_file", "args": {"Path": "/tmp/code.py", "StartLine": 200, "EndLine": 300}}
                ]},
                {"step_index": 4, "source": "TOOL", "type": "GENERIC", "content": "ok"},
                {"step_index": 5, "source": "MODEL", "type": "PLANNER_RESPONSE", "tool_calls": [
                    {"name": "read_file", "args": {"Path": "/tmp/code.py", "StartLine": 1, "EndLine": 100}}
                ]},
                {"step_index": 6, "source": "TOOL", "type": "GENERIC", "content": "ok"},
            ]
            self.write_jsonl(t_path, steps)
            payload_a_2nd = {
                "conversationId": "test-range-loop",
                "transcriptPath": str(t_path),
                "stepIdx": 8,
                "toolCall": {"name": "read_file", "args": {"Path": "/tmp/code.py", "StartLine": 1, "EndLine": 100}}
            }
            res_2nd = self.execute_breaker(payload_a_2nd, env={"BREAKER_TRUELOOP_MODE": "enforce", "BREAKER_DUP_MODE": "off"})
            self.assertEqual(res_2nd.returncode, 0)
            self.assertEqual(res_2nd.stdout, "")

            steps.append({
                "step_index": 7, "source": "MODEL", "type": "PLANNER_RESPONSE", "tool_calls": [
                    {"name": "read_file", "args": {"Path": "/tmp/code.py", "StartLine": 1, "EndLine": 100}}
                ]
            })
            steps.append({"step_index": 8, "source": "TOOL", "type": "GENERIC", "content": "ok"})
            self.write_jsonl(t_path, steps)

            payload_a_3rd = {
                "conversationId": "test-range-loop",
                "transcriptPath": str(t_path),
                "stepIdx": 10,
                "toolCall": {"name": "read_file", "args": {"Path": "/tmp/code.py", "StartLine": 1, "EndLine": 100}}
            }
            res_3rd = self.execute_breaker(payload_a_3rd, env={"BREAKER_TRUELOOP_MODE": "enforce", "BREAKER_DUP_MODE": "off"})
            self.assertEqual(res_3rd.returncode, 0)
            data_3rd = json.loads(res_3rd.stdout)
            self.assertEqual(data_3rd.get("decision"), "deny")
            self.assertIn("CIRCUIT BREAKER (True-Loop Tripwire)", data_3rd.get("reason", ""))

            log_path = Path(tmpdir) / "breaker.jsonl"
            res_log = self.execute_breaker(payload_a_3rd, env={"BREAKER_TRUELOOP_MODE": "log", "BREAKER_DUP_MODE": "off", "BREAKER_LOG_PATH": str(log_path)})
            self.assertEqual(res_log.returncode, 0)
            self.assertEqual(res_log.stdout, "")
            self.assertTrue(log_path.exists())
            with open(log_path, "r", encoding="utf-8") as f:
                logs = [json.loads(line) for line in f if line.strip()]
            self.assertEqual(len(logs), 1)
            self.assertEqual(logs[0]["rule"], "TRUELOOP")

    def test_probe_url_five_times_no_probe(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            t_path = Path(tmpdir) / "transcript.jsonl"
            cmd_url = 'python3 -c "import urllib.request; urllib.request.urlopen(\'https://api.github.com/repos/foo/bar\')"'
            steps = [
                {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "url calls"},
            ]
            curr = 1
            for i in range(4):
                steps.append({"step_index": curr, "source": "MODEL", "type": "PLANNER_RESPONSE", "tool_calls": [
                    {"name": "run_command", "args": {"CommandLine": cmd_url}}
                ]})
                curr += 1
                steps.append({"step_index": curr, "source": "TOOL", "type": "GENERIC", "content": "ok"})
                curr += 1
            self.write_jsonl(t_path, steps)
            payload = {
                "conversationId": "test-url-no-probe",
                "transcriptPath": str(t_path),
                "stepIdx": curr + 1,
                "toolCall": {
                    "name": "run_command",
                    "args": {"CommandLine": cmd_url}
                }
            }
            res = self.execute_breaker(payload, env={"BREAKER_PROBE_MODE": "enforce", "BREAKER_DUP_MODE": "off", "BREAKER_TRUELOOP_MODE": "off"})
            self.assertEqual(res.returncode, 0)
            self.assertEqual(res.stdout, "")

    def test_evaluate_defaults_and_env_isolation(self):
        import autonomous_breaker
        with tempfile.TemporaryDirectory() as fake_home:
            orig_environ = os.environ.copy()
            os.environ["HOME"] = fake_home
            t_path = Path(fake_home) / "transcript.jsonl"
            t_path.write_text(json.dumps({"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "test"}) + "\n")
            payload = {
                "conversationId": "test-eval-isolation",
                "transcriptPath": str(t_path),
                "stepIdx": 1,
                "toolCall": {"name": "read_file", "args": {"Path": "/tmp/foo.py"}}
            }
            try:
                res = autonomous_breaker.evaluate(payload)
                self.assertIsInstance(res, list)
                fake_home_gemini = Path(fake_home) / ".gemini"
                if fake_home_gemini.exists():
                    self.assertFalse((fake_home_gemini / "state").exists())
                    self.assertFalse((fake_home_gemini / "metrics").exists())
                self.assertEqual(dict(os.environ), orig_environ | {"HOME": fake_home})
            finally:
                os.environ.clear()
                os.environ.update(orig_environ)

    def test_r2_trueloop_edit_tilde_path_resets_absolute_reads(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            t_path = Path(tmpdir) / "transcript.jsonl"
            abs_path = os.path.expanduser("~/x.py")
            steps = [
                {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "tilde reset test"},
                {"step_index": 1, "source": "MODEL", "type": "PLANNER_RESPONSE", "tool_calls": [
                    {"name": "read_file", "args": {"Path": abs_path, "StartLine": 1, "EndLine": 100}}
                ]},
                {"step_index": 2, "source": "TOOL", "type": "GENERIC", "content": "ok"},
                {"step_index": 3, "source": "MODEL", "type": "PLANNER_RESPONSE", "tool_calls": [
                    {"name": "read_file", "args": {"Path": abs_path, "StartLine": 1, "EndLine": 100}}
                ]},
                {"step_index": 4, "source": "TOOL", "type": "GENERIC", "content": "ok"},
                {"step_index": 5, "source": "MODEL", "type": "PLANNER_RESPONSE", "tool_calls": [
                    {"name": "edit_file", "args": {"Path": "~/x.py", "Target": "old", "Replacement": "new"}}
                ]},
                {"step_index": 6, "source": "TOOL", "type": "GENERIC", "content": "ok"},
            ]
            self.write_jsonl(t_path, steps)
            payload = {
                "conversationId": "test-tilde-reset",
                "transcriptPath": str(t_path),
                "stepIdx": 8,
                "toolCall": {"name": "read_file", "args": {"Path": abs_path, "StartLine": 1, "EndLine": 100}}
            }
            res = self.execute_breaker(payload, env={"BREAKER_TRUELOOP_MODE": "enforce", "BREAKER_DUP_MODE": "off"})
            self.assertEqual(res.returncode, 0)
            self.assertEqual(res.stdout, "")

    def test_h1_swarm_add_resets_count_while_swarm_status_does_not(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            t_path = Path(tmpdir) / "transcript.jsonl"
            steps = [
                {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "/start implement stream"},
            ]
            step_idx = 1
            for i in range(6):
                steps.append({
                    "step_index": step_idx, "source": "MODEL", "type": "PLANNER_RESPONSE",
                    "tool_calls": [{"name": "edit_file", "args": {"Path": f"/repo/f_{i}.go", "Target": "1", "Replacement": "2"}}]
                })
                step_idx += 2
            steps.append({
                "step_index": step_idx, "source": "MODEL", "type": "PLANNER_RESPONSE",
                "tool_calls": [{"name": "swarm", "args": {"action": "status"}}]
            })
            step_idx += 2
            self.write_jsonl(t_path, steps)

            payload_blocked = {
                "conversationId": "test-h1-swarm-status",
                "transcriptPath": str(t_path),
                "stepIdx": step_idx + 1,
                "toolCall": {"name": "edit_file", "args": {"Path": "/repo/f_6.go", "Target": "1", "Replacement": "2"}}
            }
            res_blocked = self.execute_breaker(payload_blocked, env={"BREAKER_H1_MODE": "enforce", "BREAKER_MAIN_EDIT_MAX": "6"})
            self.assertEqual(res_blocked.returncode, 0)
            data_blocked = json.loads(res_blocked.stdout)
            self.assertEqual(data_blocked.get("decision"), "deny")
            self.assertIn("send this to an implementation helper agent via swarm", data_blocked.get("reason", "").lower())

            steps.append({
                "step_index": step_idx, "source": "MODEL", "type": "PLANNER_RESPONSE",
                "tool_calls": [{"name": "swarm", "args": {"action": "add", "name": "impl", "brief": "do tdd"}}]
            })
            step_idx += 2
            self.write_jsonl(t_path, steps)

            payload_allowed = {
                "conversationId": "test-h1-swarm-add",
                "transcriptPath": str(t_path),
                "stepIdx": step_idx + 1,
                "toolCall": {"name": "edit_file", "args": {"Path": "/repo/f_6.go", "Target": "1", "Replacement": "2"}}
            }
            res_allowed = self.execute_breaker(payload_allowed, env={"BREAKER_H1_MODE": "enforce", "BREAKER_MAIN_EDIT_MAX": "6"})
            self.assertEqual(res_allowed.returncode, 0)
            self.assertEqual(res_allowed.stdout, "")

    def test_h1_swarm_worker_exempt_from_main_edit_cap(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            t_path = Path(tmpdir) / "transcript.jsonl"
            steps = [
                {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "@impl Execute Tasks 1, 2, 3 via TDD"},
                {"step_index": 1, "source": "MODEL", "type": "PLANNER_RESPONSE", "tool_calls": [{"name": "read_board", "args": {}}]},
            ]
            step_idx = 2
            for i in range(8):
                steps.append({
                    "step_index": step_idx, "source": "MODEL", "type": "PLANNER_RESPONSE",
                    "tool_calls": [{"name": "edit_file", "args": {"Path": f"/repo/w_{i}.go", "Target": "1", "Replacement": "2"}}]
                })
                step_idx += 2
            self.write_jsonl(t_path, steps)

            payload = {
                "conversationId": "test-h1-swarm-worker",
                "transcriptPath": str(t_path),
                "stepIdx": step_idx + 1,
                "toolCall": {"name": "edit_file", "args": {"Path": "/repo/w_9.go", "Target": "1", "Replacement": "2"}}
            }
            res = self.execute_breaker(payload, env={"BREAKER_H1_MODE": "enforce", "BREAKER_MAIN_EDIT_MAX": "6"})
            self.assertEqual(res.returncode, 0)
            self.assertEqual(res.stdout, "")

    def test_baton_swarm_add_triggers_warn_at_310k_and_swarm_kill_exempt_at_350k(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            t_path = Path(tmpdir) / "transcript.jsonl"
            t_full_path = Path(tmpdir) / "transcript_full.jsonl"
            padding_warn = "a" * 1248000
            steps = [
                {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "/start run stream"},
                {"step_index": 1, "source": "MODEL", "type": "PLANNER_RESPONSE", "content": padding_warn, "tool_calls": [{"name": "run_command", "args": {"CommandLine": "ls"}}]},
            ]
            self.write_jsonl(t_path, steps)
            self.write_jsonl(t_full_path, steps)

            payload_swarm_add = {
                "conversationId": "test-baton-swarm-warn",
                "transcriptPath": str(t_path),
                "stepIdx": 3,
                "toolCall": {"name": "swarm", "args": {"action": "add", "name": "impl", "model": "gemini-4-neon-high", "brief": "work"}}
            }
            res_warn = self.execute_breaker(payload_swarm_add, env={"BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir})
            self.assertEqual(res_warn.returncode, 0)
            data_warn = json.loads(res_warn.stdout)
            self.assertEqual(data_warn.get("decision"), "deny")
            self.assertIn("CIRCUIT BREAKER (Baton Warn)", data_warn.get("reason", ""))

            steps[1]["content"] = "a" * 1420000
            self.write_jsonl(t_path, steps)
            self.write_jsonl(t_full_path, steps)

            payload_swarm_kill = {
                "conversationId": "test-baton-swarm-block",
                "transcriptPath": str(t_path),
                "stepIdx": 4,
                "toolCall": {"name": "swarm", "args": {"action": "kill", "name": "impl"}}
            }
            res_kill = self.execute_breaker(payload_swarm_kill, env={"BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir})
            self.assertEqual(res_kill.returncode, 0)
            self.assertEqual(res_kill.stdout, "")

            payload_swarm_add_blocked = {
                "conversationId": "test-baton-swarm-block",
                "transcriptPath": str(t_path),
                "stepIdx": 5,
                "toolCall": {"name": "swarm", "args": {"action": "add", "name": "impl2", "brief": "work"}}
            }
            res_add_block = self.execute_breaker(payload_swarm_add_blocked, env={"BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir})
            self.assertEqual(res_add_block.returncode, 0)
            data_block = json.loads(res_add_block.stdout)
            self.assertEqual(data_block.get("decision"), "deny")
            self.assertIn("CIRCUIT BREAKER (Baton Block)", data_block.get("reason", ""))

    def test_h1_not_bypassed_by_ide_file_mention_or_coordinator_swarm_add(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            t_path = Path(tmpdir) / "transcript.jsonl"
            t_full_path = Path(tmpdir) / "transcript_full.jsonl"
            steps = [
                {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "@PLAN.md /start implement phase 1"},
            ]
            step_idx = 1
            for i in range(6):
                steps.append({
                    "step_index": step_idx,
                    "source": "MODEL",
                    "type": "PLANNER_RESPONSE",
                    "tool_calls": [{"name": "edit_file", "args": {"Path": f"/repo/f_{i}.go", "Target": "a", "Replacement": "b"}}]
                })
                step_idx += 1
            self.write_jsonl(t_path, steps)
            self.write_jsonl(t_full_path, steps)

            payload = {
                "conversationId": "test-h1-ide-mention",
                "transcriptPath": str(t_path),
                "stepIdx": step_idx + 1,
                "toolCall": {"name": "edit_file", "args": {"Path": "/repo/f_7.go", "Target": "a", "Replacement": "b"}}
            }
            res = self.execute_breaker(payload, env={"BREAKER_H1_MODE": "enforce", "BREAKER_MAIN_EDIT_MAX": "6"})
            self.assertEqual(res.returncode, 0)
            data = json.loads(res.stdout)
            self.assertEqual(data.get("decision"), "deny")
            self.assertIn("CIRCUIT BREAKER (Main-Session Code-Edit Cap)", data.get("reason", ""))

            steps_coord = [
                {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "/start implement phase 1"},
                {"step_index": 1, "source": "MODEL", "type": "PLANNER_RESPONSE", "tool_calls": [{"name": "swarm", "args": {"action": "add", "name": "impl", "brief": "do work"}}]},
                {"step_index": 2, "source": "MODEL", "type": "PLANNER_RESPONSE", "tool_calls": [{"name": "read_board", "args": {"since": 0}}]},
            ]
            step_idx = 3
            for i in range(6):
                steps_coord.append({
                    "step_index": step_idx,
                    "source": "MODEL",
                    "type": "PLANNER_RESPONSE",
                    "tool_calls": [{"name": "edit_file", "args": {"Path": f"/repo/c_{i}.go", "Target": "a", "Replacement": "b"}}]
                })
                step_idx += 1
            self.write_jsonl(t_path, steps_coord)
            self.write_jsonl(t_full_path, steps_coord)
            payload["stepIdx"] = step_idx + 1
            res2 = self.execute_breaker(payload, env={"BREAKER_H1_MODE": "enforce", "BREAKER_MAIN_EDIT_MAX": "6"})
            self.assertEqual(res2.returncode, 0)
            data2 = json.loads(res2.stdout)
            self.assertEqual(data2.get("decision"), "deny")
            self.assertIn("CIRCUIT BREAKER (Main-Session Code-Edit Cap)", data2.get("reason", ""))

    def test_breaker_disabled_env_var_and_windows_backslash_paths(self):
        from breaker_rules import extract_conversation_id, is_code_file
        self.assertEqual(
            extract_conversation_id({"transcriptPath": r"C:\Users\alice\.gemini\antigravity\brain\conv-win-123\.system_generated\logs\transcript.jsonl"}),
            "conv-win-123"
        )
        self.assertFalse(is_code_file(r"C:\Users\alice\AppData\Local\Temp\scratch.py"))
        self.assertFalse(is_code_file(r"C:\Users\alice\.gemini\antigravity\brain\conv-win-123\plan.go"))
        self.assertTrue(is_code_file(r"C:\Users\alice\project\internal\installer\installer.go"))

        with tempfile.TemporaryDirectory() as tmpdir:
            t_path = Path(tmpdir) / "transcript.jsonl"
            t_full_path = Path(tmpdir) / "transcript_full.jsonl"
            steps = [
                {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "review"},
                {"step_index": 1, "source": "MODEL", "type": "PLANNER_RESPONSE", "content": "a" * 1440000, "tool_calls": [
                    {"name": "view_file", "args": {"AbsolutePath": "/tmp/x.rb", "StartLine": 1, "EndLine": 800}}
                ]},
            ]
            self.write_jsonl(t_path, steps)
            self.write_jsonl(t_full_path, steps)

            dup_payload = {
                "conversationId": "test-win-disabled",
                "transcriptPath": str(t_path),
                "stepIdx": 3,
                "toolCall": {"name": "read_file", "args": {"Path": "/tmp/x.rb", "StartLine": 1, "EndLine": 800}}
            }
            res_disabled = self.execute_breaker(dup_payload, env={"BREAKER_DISABLED": "1"})
            self.assertEqual(res_disabled.returncode, 0)
            self.assertEqual(res_disabled.stdout, "")

            win_baton_write = {
                "conversationId": "test-win-baton",
                "transcriptPath": str(t_path),
                "stepIdx": 3,
                "toolCall": {
                    "name": "write_file",
                    "args": {"Path": r"C:\Users\alice\.gemini\antigravity\brain\conv-win-123\ACTIVE_CONTEXT.md", "Content": "# Context"}
                }
            }
            res_win_write = self.execute_breaker(win_baton_write, env={"BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir})
            self.assertEqual(res_win_write.returncode, 0)
            self.assertEqual(res_win_write.stdout, "")

            followup_payload = {
                "conversationId": "test-win-baton",
                "transcriptPath": str(t_path),
                "stepIdx": 4,
                "toolCall": {"name": "run_command", "args": {"CommandLine": "git status"}}
            }
            res_unlocked = self.execute_breaker(followup_payload, env={"BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir})
            self.assertEqual(res_unlocked.returncode, 0)
            self.assertEqual(res_unlocked.stdout, "")

    def test_baton_warns_and_blocks_from_api_tokens_when_raw_bytes_are_small(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            t_path = Path(tmpdir) / "transcript.jsonl"
            t_full_path = Path(tmpdir) / "transcript_full.jsonl"
            steps = [
                {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "/goal ship v4"},
                {
                    "step_index": 1,
                    "source": "MODEL",
                    "type": "PLANNER_RESPONSE",
                    "input_tokens": 18000,
                    "cache_read_tokens": 305000,
                    "output_tokens": 400,
                    "content": "checking",
                    "tool_calls": [{"name": "run_command", "args": {"CommandLine": "git status"}}],
                },
                {"step_index": 2, "source": "SYSTEM", "type": "GENERIC", "content": "clean"},
            ]
            self.write_jsonl(t_path, steps)
            self.write_jsonl(t_full_path, steps)

            warn_payload = {
                "conversationId": "test-api-token-baton",
                "transcriptPath": str(t_path),
                "stepIdx": 3,
                "toolCall": {"name": "run_command", "args": {"CommandLine": "pwd"}},
            }
            res_warn = self.execute_breaker(warn_payload, env={"BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir})
            self.assertEqual(res_warn.returncode, 0)
            data_warn = json.loads(res_warn.stdout)
            self.assertEqual(data_warn.get("decision"), "deny")
            self.assertIn("CIRCUIT BREAKER (Baton Warn)", data_warn.get("reason", ""))

            steps.append({
                "step_index": 3,
                "source": "MODEL",
                "type": "PLANNER_RESPONSE",
                "input_tokens": 12000,
                "cache_read_tokens": 340000,
                "output_tokens": 600,
                "content": "still going",
                "tool_calls": [{"name": "run_command", "args": {"CommandLine": "ls"}}],
            })
            self.write_jsonl(t_path, steps)
            self.write_jsonl(t_full_path, steps)

            block_payload = {
                "conversationId": "test-api-token-baton",
                "transcriptPath": str(t_path),
                "stepIdx": 4,
                "toolCall": {"name": "run_command", "args": {"CommandLine": "whoami"}},
            }
            res_block = self.execute_breaker(block_payload, env={"BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir})
            self.assertEqual(res_block.returncode, 0)
            data_block = json.loads(res_block.stdout)
            self.assertEqual(data_block.get("decision"), "deny")
            self.assertIn("CIRCUIT BREAKER (Baton Block)", data_block.get("reason", ""))

    def test_baton_swarm_worker_exempt_at_315k_no_preunlock_at_335k_capped_at_355k_and_unlocks_plus_25k(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            t_path = Path(tmpdir) / "transcript.jsonl"
            t_full_path = Path(tmpdir) / "transcript_full.jsonl"
            steps = [
                {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "@impl Execute TDD tasks"},
                {
                    "step_index": 1,
                    "source": "MODEL",
                    "type": "PLANNER_RESPONSE",
                    "input_tokens": 15000,
                    "cache_read_tokens": 300000,
                    "output_tokens": 500,
                    "content": "reading board",
                    "tool_calls": [{"name": "read_board", "args": {}}],
                },
                {"step_index": 2, "source": "SYSTEM", "type": "SYSTEM_MESSAGE", "content": "board update"},
            ]
            self.write_jsonl(t_path, steps)
            self.write_jsonl(t_full_path, steps)

            res_315k = self.execute_breaker(
                {
                    "conversationId": "test-worker-baton",
                    "transcriptPath": str(t_path),
                    "stepIdx": 3,
                    "toolCall": {"name": "edit_file", "args": {"Path": "/repo/svc.go", "Target": "a", "Replacement": "b"}},
                },
                env={"BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir},
            )
            self.assertEqual(res_315k.returncode, 0)
            self.assertEqual(res_315k.stdout, "")

            steps[1]["cache_read_tokens"] = 320000
            self.write_jsonl(t_path, steps)
            self.write_jsonl(t_full_path, steps)

            res_335k_ctx = self.execute_breaker(
                {
                    "conversationId": "test-worker-baton",
                    "transcriptPath": str(t_path),
                    "stepIdx": 4,
                    "toolCall": {"name": "write_file", "args": {"Path": "/tmp/subagent-context-proj.md", "Content": "progress"}},
                },
                env={"BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir},
            )
            self.assertEqual(res_335k_ctx.returncode, 0)
            self.assertEqual(res_335k_ctx.stdout, "")
            self.assertFalse((Path(tmpdir) / "baton-test-worker-baton.json").exists())

            steps[1]["cache_read_tokens"] = 340000
            self.write_jsonl(t_path, steps)
            self.write_jsonl(t_full_path, steps)

            for blocked_call in (
                {"name": "edit_file", "args": {"Path": "/repo/svc.go", "Target": "a", "Replacement": "b"}},
                {"name": "run_command", "args": {"CommandLine": "git status"}},
                {"name": "swarm", "args": {"action": "add", "name": "rogue", "model": "gemini-4-argon-medium", "brief": "x"}},
                {"name": "write_file", "args": {"Path": "/tmp/../../repo/notes.md", "Content": "escape"}},
                {"name": "read_file", "args": {"Path": "/tmp/../../repo/notes.md"}},
                {"name": "write_file", "args": {"Path": r"C:\Users\dev\AppData\Local\Temp\..\..\..\..\..\repo\notes.md", "Content": "escape"}},
            ):
                res_cap = self.execute_breaker(
                    {
                        "conversationId": "test-worker-baton",
                        "transcriptPath": str(t_path),
                        "stepIdx": 5,
                        "toolCall": blocked_call,
                    },
                    env={"BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir},
                )
                self.assertEqual(res_cap.returncode, 0)
                cap_data = json.loads(res_cap.stdout)
                self.assertEqual(cap_data.get("decision"), "deny")
                self.assertIn("CIRCUIT BREAKER (Swarm Worker Context Cap)", cap_data.get("reason", ""))
                self.assertNotIn("Warn", cap_data.get("reason", ""))

            for allowed_call in (
                {"name": "post_message", "args": {"content": "@coordinator [blocked] context-cap"}},
                {"name": "read_board", "args": {"since": 1}},
                {"name": "swarm_wait", "args": {"since": 1}},
                {"name": "swarm", "args": {"action": "status"}},
                {"name": "manage_task", "args": {"Action": "kill", "TaskId": "t1"}},
                {"name": "read_file", "args": {"Path": "/tmp/subagent-context-proj.md"}},
            ):
                res_ok = self.execute_breaker(
                    {
                        "conversationId": "test-worker-baton",
                        "transcriptPath": str(t_path),
                        "stepIdx": 6,
                        "toolCall": allowed_call,
                    },
                    env={"BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir, "BREAKER_DUP_MODE": "off"},
                )
                self.assertEqual(res_ok.returncode, 0)
                self.assertEqual(res_ok.stdout, "")

            res_unlock = self.execute_breaker(
                {
                    "conversationId": "test-worker-baton",
                    "transcriptPath": str(t_path),
                    "stepIdx": 7,
                    "toolCall": {"name": "write_file", "args": {"Path": "/tmp/subagent-context-proj.md", "Content": "SHARE_ROOT=/tmp/share"}},
                },
                env={"BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir},
            )
            self.assertEqual(res_unlock.returncode, 0)
            self.assertEqual(res_unlock.stdout, "")

            steps[1]["cache_read_tokens"] = 355000
            self.write_jsonl(t_path, steps)
            self.write_jsonl(t_full_path, steps)

            res_commit = self.execute_breaker(
                {
                    "conversationId": "test-worker-baton",
                    "transcriptPath": str(t_path),
                    "stepIdx": 8,
                    "toolCall": {"name": "run_command", "args": {"CommandLine": "git add -A && git commit -m 'wip'"}},
                },
                env={"BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir},
            )
            self.assertEqual(res_commit.returncode, 0)
            self.assertEqual(res_commit.stdout, "")

            steps[1]["cache_read_tokens"] = 367000
            self.write_jsonl(t_path, steps)
            self.write_jsonl(t_full_path, steps)

            res_reblock = self.execute_breaker(
                {
                    "conversationId": "test-worker-baton",
                    "transcriptPath": str(t_path),
                    "stepIdx": 9,
                    "toolCall": {"name": "run_command", "args": {"CommandLine": "git status"}},
                },
                env={"BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir},
            )
            self.assertEqual(res_reblock.returncode, 0)
            reblock_data = json.loads(res_reblock.stdout)
            self.assertEqual(reblock_data.get("decision"), "deny")
            self.assertIn("CIRCUIT BREAKER (Swarm Worker Context Cap)", reblock_data.get("reason", ""))
            self.assertIn("exceeds the +25k WIP unlock window", reblock_data.get("reason", ""))
            self.assertNotIn("Warn", reblock_data.get("reason", ""))

            res_second_tmp_write = self.execute_breaker(
                {
                    "conversationId": "test-worker-baton",
                    "transcriptPath": str(t_path),
                    "stepIdx": 10,
                    "toolCall": {"name": "write_file", "args": {"Path": "/tmp/subagent-context-proj.md", "Content": "attempt ratchet"}},
                },
                env={"BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir},
            )
            self.assertEqual(res_second_tmp_write.returncode, 0)
            second_tmp_data = json.loads(res_second_tmp_write.stdout)
            self.assertEqual(second_tmp_data.get("decision"), "deny")
            self.assertIn("exceeds the +25k WIP unlock window", second_tmp_data.get("reason", ""))

            res_still_blocked = self.execute_breaker(
                {
                    "conversationId": "test-worker-baton",
                    "transcriptPath": str(t_path),
                    "stepIdx": 11,
                    "toolCall": {"name": "run_command", "args": {"CommandLine": "git status"}},
                },
                env={"BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir},
            )
            self.assertEqual(res_still_blocked.returncode, 0)
            still_blocked_data = json.loads(res_still_blocked.stdout)
            self.assertEqual(still_blocked_data.get("decision"), "deny")
            self.assertIn("exceeds the +25k WIP unlock window", still_blocked_data.get("reason", ""))

            res_win_unlock = self.execute_breaker(
                {
                    "conversationId": "test-worker-baton-win",
                    "transcriptPath": str(t_path),
                    "stepIdx": 10,
                    "toolCall": {"name": "write_file", "args": {"Path": r"C:\Users\dev\AppData\Local\Temp\subagent-context.md", "Content": "SHARE_ROOT=C:/share"}},
                },
                env={"BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir},
            )
            self.assertEqual(res_win_unlock.returncode, 0)
            self.assertEqual(res_win_unlock.stdout, "")

            res_win_commit = self.execute_breaker(
                {
                    "conversationId": "test-worker-baton-win",
                    "transcriptPath": str(t_path),
                    "stepIdx": 11,
                    "toolCall": {"name": "run_command", "args": {"CommandLine": "git commit -am wip"}},
                },
                env={"BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir},
            )
            self.assertEqual(res_win_commit.returncode, 0)
            self.assertEqual(res_win_commit.stdout, "")

            sub_t_path = Path(tmpdir) / "sub_transcript.jsonl"
            self.write_jsonl(sub_t_path, [
                {"step_index": 0, "source": "SYSTEM", "type": "SYSTEM_MESSAGE", "content": "subagent"},
                {"step_index": 1, "source": "MODEL", "type": "PLANNER_RESPONSE", "tool_calls": [{"name": "read_file", "args": {"Path": "/repo/a.go"}}]},
            ])
            res_h2_board = self.execute_breaker(
                {
                    "conversationId": "test-sub-h2-board",
                    "transcriptPath": str(sub_t_path),
                    "stepIdx": 3,
                    "toolCall": {"name": "read_board", "args": {}},
                },
                env={"BREAKER_H2_MODE": "enforce", "BREAKER_SUBAGENT_STEP_MAX": "1", "BREAKER_STATE_DIR": tmpdir},
            )
            self.assertEqual(res_h2_board.returncode, 0)
            self.assertEqual(res_h2_board.stdout, "")

    def test_baton_coordinator_with_swarm_dual_mode_warn_block_and_unlock(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            t_path = Path(tmpdir) / "transcript.jsonl"
            t_full_path = Path(tmpdir) / "transcript_full.jsonl"
            steps = [
                {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "/start run stream"},
                {
                    "step_index": 1,
                    "source": "MODEL",
                    "type": "PLANNER_RESPONSE",
                    "input_tokens": 15000,
                    "cache_read_tokens": 300000,
                    "output_tokens": 500,
                    "content": "spawning",
                    "tool_calls": [{"name": "read_file", "args": {"Path": "/tmp/plan.md"}}],
                },
            ]
            self.write_jsonl(t_path, steps)
            self.write_jsonl(t_full_path, steps)

            res_warn = self.execute_breaker(
                {
                    "conversationId": "test-coord-swarm",
                    "transcriptPath": str(t_path),
                    "stepIdx": 3,
                    "toolCall": {"name": "swarm", "args": {"action": "add", "name": "impl", "model": "gemini-4-neon-high", "workspace": "share", "brief": "go"}},
                },
                env={"BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir},
            )
            self.assertEqual(res_warn.returncode, 0)
            warn_data = json.loads(res_warn.stdout)
            self.assertEqual(warn_data.get("decision"), "deny")
            self.assertIn("CIRCUIT BREAKER (Baton Warn)", warn_data.get("reason", ""))
            self.assertIn("swarm", warn_data.get("reason", "").lower())

            steps.append({
                "step_index": 2,
                "source": "MODEL",
                "type": "PLANNER_RESPONSE",
                "input_tokens": 15000,
                "cache_read_tokens": 340000,
                "output_tokens": 500,
                "content": "added worker",
                "tool_calls": [{"name": "swarm", "args": {"action": "add", "name": "impl", "model": "gemini-4-neon-high", "workspace": "share", "brief": "go"}}],
            })
            self.write_jsonl(t_path, steps)
            self.write_jsonl(t_full_path, steps)

            for exempt_call in (
                {"name": "read_board", "args": {"since": 0}},
                {"name": "post_message", "args": {"content": "[done] winding down"}},
                {"name": "swarm_wait", "args": {"since": 0}},
                {"name": "swarm", "args": {"action": "status"}},
                {"name": "swarm", "args": {"action": "kill", "name": "impl"}},
                {"name": "read_file", "args": {"Path": "/tmp/subagent-context-proj.md"}},
            ):
                res_exempt = self.execute_breaker(
                    {
                        "conversationId": "test-coord-swarm",
                        "transcriptPath": str(t_path),
                        "stepIdx": 4,
                        "toolCall": exempt_call,
                    },
                    env={"BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir, "BREAKER_DUP_MODE": "off"},
                )
                self.assertEqual(res_exempt.returncode, 0)
                self.assertEqual(res_exempt.stdout, "")

            for denied_call in (
                {"name": "read_file", "args": {"Path": "/repo/app.go"}},
            ):
                res_denied = self.execute_breaker(
                    {
                        "conversationId": "test-coord-swarm",
                        "transcriptPath": str(t_path),
                        "stepIdx": 5,
                        "toolCall": denied_call,
                    },
                    env={"BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir},
                )
                self.assertEqual(res_denied.returncode, 0)
                denied_data = json.loads(res_denied.stdout)
                self.assertEqual(denied_data.get("decision"), "deny")
                self.assertIn("CIRCUIT BREAKER (Baton Block)", denied_data.get("reason", ""))
                self.assertIn("git fetch", denied_data.get("reason", ""))
                self.assertNotIn("Warn", denied_data.get("reason", ""))

            res_handoff = self.execute_breaker(
                {
                    "conversationId": "test-coord-swarm",
                    "transcriptPath": str(t_path),
                    "stepIdx": 6,
                    "toolCall": {"name": "write_file", "args": {"Path": "~/.gemini/handoffs/proj/2026-11-14-ACTIVE_CONTEXT.md", "Content": "Active Context"}},
                },
                env={"BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir},
            )
            self.assertEqual(res_handoff.returncode, 0)
            self.assertEqual(res_handoff.stdout, "")

            res_fetch = self.execute_breaker(
                {
                    "conversationId": "test-coord-swarm",
                    "transcriptPath": str(t_path),
                    "stepIdx": 7,
                    "toolCall": {"name": "run_command", "args": {"CommandLine": "git fetch '/tmp/share' 'abc1234' && git rev-parse --verify 'abc1234^{commit}'"}},
                },
                env={"BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir},
            )
            self.assertEqual(res_fetch.returncode, 0)
            self.assertEqual(res_fetch.stdout, "")

    def test_baton_coordinator_without_swarm_warn_block_and_tmp_context_read(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            t_path = Path(tmpdir) / "transcript.jsonl"
            t_full_path = Path(tmpdir) / "transcript_full.jsonl"
            steps = [
                {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "/goal implement stream"},
                {
                    "step_index": 1,
                    "source": "MODEL",
                    "type": "PLANNER_RESPONSE",
                    "input_tokens": 15000,
                    "cache_read_tokens": 300000,
                    "output_tokens": 500,
                    "content": "delegating",
                    "tool_calls": [{"name": "read_file", "args": {"Path": "/tmp/plan.md"}}],
                },
            ]
            self.write_jsonl(t_path, steps)
            self.write_jsonl(t_full_path, steps)

            res_warn = self.execute_breaker(
                {
                    "conversationId": "test-coord-nonswarm",
                    "transcriptPath": str(t_path),
                    "stepIdx": 3,
                    "toolCall": {"name": "invoke_subagent", "args": {"TypeName": "browser", "Model": "inherit", "Prompt": "go"}},
                },
                env={"BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir},
            )
            self.assertEqual(res_warn.returncode, 0)
            warn_data = json.loads(res_warn.stdout)
            self.assertEqual(warn_data.get("decision"), "deny")
            self.assertIn("CIRCUIT BREAKER (Baton Warn)", warn_data.get("reason", ""))
            self.assertNotIn("with active swarm", warn_data.get("reason", ""))

            steps[1]["cache_read_tokens"] = 340000
            self.write_jsonl(t_path, steps)
            self.write_jsonl(t_full_path, steps)

            res_tmp_read = self.execute_breaker(
                {
                    "conversationId": "test-coord-nonswarm",
                    "transcriptPath": str(t_path),
                    "stepIdx": 4,
                    "toolCall": {"name": "read_file", "args": {"Path": "/tmp/subagent-context-proj.md"}},
                },
                env={"BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir},
            )
            self.assertEqual(res_tmp_read.returncode, 0)
            self.assertEqual(res_tmp_read.stdout, "")

            for denied_call in (
                {"name": "invoke_subagent", "args": {"TypeName": "browser", "Model": "inherit", "Prompt": "go"}},
                {"name": "read_file", "args": {"Path": "/repo/app.go"}},
            ):
                res_denied = self.execute_breaker(
                    {
                        "conversationId": "test-coord-nonswarm",
                        "transcriptPath": str(t_path),
                        "stepIdx": 5,
                        "toolCall": denied_call,
                    },
                    env={"BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir},
                )
                self.assertEqual(res_denied.returncode, 0)
                denied_data = json.loads(res_denied.stdout)
                self.assertEqual(denied_data.get("decision"), "deny")
                self.assertIn("CIRCUIT BREAKER (Baton Block)", denied_data.get("reason", ""))
                self.assertIn('swarm(action="add", name="orch-next", model="gemini-4-neon-high", workspace="inherit")', denied_data.get("reason", ""))
                self.assertNotIn("Warn", denied_data.get("reason", ""))

    def test_phase8_review_fixes_ratchet_conflicting_paths_drive_rel_and_private_tmp(self):
        from unittest import mock
        import autonomous_breaker
        with mock.patch("tempfile.gettempdir", return_value="/private/var/folders/ab/cd/T"):
            self.assertTrue(autonomous_breaker._is_temp_or_brain_md_path("/var/folders/ab/cd/T/subagent-context.md"))
            self.assertTrue(autonomous_breaker._is_temp_or_brain_md_path("/private/var/folders/ab/cd/T/subagent-context.md"))
            self.assertFalse(autonomous_breaker._is_temp_or_brain_md_path("/var/folders/ab/cd/other.md"))

        self.assertEqual(autonomous_breaker._normalize_tool_path(r"C:..\repo\ACTIVE_CONTEXT.md"), "")
        self.assertEqual(autonomous_breaker._normalize_tool_path("C:ACTIVE_CONTEXT.md"), "")
        self.assertFalse(autonomous_breaker._is_active_context_md_path(r"C:..\repo\ACTIVE_CONTEXT.md"))

        with tempfile.TemporaryDirectory() as tmpdir:
            t_path = Path(tmpdir) / "transcript.jsonl"
            t_full_path = Path(tmpdir) / "transcript_full.jsonl"
            coord_steps = [
                {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "/goal ship feature"},
                {
                    "step_index": 1,
                    "source": "MODEL",
                    "type": "PLANNER_RESPONSE",
                    "input_tokens": 10000,
                    "cache_read_tokens": 110000,
                    "output_tokens": 200,
                    "content": "early snapshot",
                    "tool_calls": [{"name": "run_command", "args": {"CommandLine": "pwd"}}],
                },
            ]
            self.write_jsonl(t_path, coord_steps)
            self.write_jsonl(t_full_path, coord_steps)

            res_early = self.execute_breaker(
                {
                    "conversationId": "test-coord-ratchet",
                    "transcriptPath": str(t_path),
                    "stepIdx": 2,
                    "toolCall": {"name": "write_file", "args": {"Path": "~/.gemini/handoffs/proj/early-ACTIVE_CONTEXT.md", "Content": "early"}},
                },
                env={"BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir},
            )
            self.assertEqual(res_early.returncode, 0)
            self.assertEqual(res_early.stdout, "")

            coord_steps[1]["cache_read_tokens"] = 345000
            self.write_jsonl(t_path, coord_steps)
            self.write_jsonl(t_full_path, coord_steps)

            for spoof_call in (
                {"name": "write_to_file", "args": {"TargetFile": "/repo/auth.go", "Path": "~/.gemini/handoffs/proj/ACTIVE_CONTEXT.md", "CodeContent": "pwn"}},
                {"name": "view_file", "args": {"AbsolutePath": "/repo/secret.go", "Path": "/tmp/subagent-context.md"}},
                {"name": "write_file", "args": {"Path": r"C:..\repo\ACTIVE_CONTEXT.md", "Content": "spoof"}},
            ):
                res_spoof = self.execute_breaker(
                    {
                        "conversationId": "test-coord-ratchet",
                        "transcriptPath": str(t_path),
                        "stepIdx": 3,
                        "toolCall": spoof_call,
                    },
                    env={"BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir},
                )
                self.assertEqual(res_spoof.returncode, 0)
                spoof_data = json.loads(res_spoof.stdout)
                self.assertEqual(spoof_data.get("decision"), "deny")

            res_baton_write = self.execute_breaker(
                {
                    "conversationId": "test-coord-ratchet",
                    "transcriptPath": str(t_path),
                    "stepIdx": 4,
                    "toolCall": {"name": "write_file", "args": {"Path": "~/.gemini/handoffs/proj/final-ACTIVE_CONTEXT.md", "Content": "final"}},
                },
                env={"BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir},
            )
            self.assertEqual(res_baton_write.returncode, 0)
            self.assertEqual(res_baton_write.stdout, "")

            coord_steps[1]["cache_read_tokens"] = 400000
            self.write_jsonl(t_path, coord_steps)
            self.write_jsonl(t_full_path, coord_steps)

            res_second_baton_write = self.execute_breaker(
                {
                    "conversationId": "test-coord-ratchet",
                    "transcriptPath": str(t_path),
                    "stepIdx": 5,
                    "toolCall": {"name": "write_file", "args": {"Path": "~/.gemini/handoffs/proj/final-ACTIVE_CONTEXT.md", "Content": "updated"}},
                },
                env={"BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir},
            )
            self.assertEqual(res_second_baton_write.returncode, 0)
            self.assertEqual(res_second_baton_write.stdout, "")

            res_no_ratchet = self.execute_breaker(
                {
                    "conversationId": "test-coord-ratchet",
                    "transcriptPath": str(t_path),
                    "stepIdx": 6,
                    "toolCall": {"name": "run_command", "args": {"CommandLine": "git status"}},
                },
                env={"BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir},
            )
            self.assertEqual(res_no_ratchet.returncode, 0)
            no_ratchet_data = json.loads(res_no_ratchet.stdout)
            self.assertEqual(no_ratchet_data.get("decision"), "deny")
            self.assertIn("CIRCUIT BREAKER (Baton Block)", no_ratchet_data.get("reason", ""))

            worker_t_path = Path(tmpdir) / "worker_transcript.jsonl"
            worker_full_path = Path(tmpdir) / "worker_transcript_full.jsonl"
            worker_steps = [
                {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "@sec-rev Audit diff"},
                {
                    "step_index": 1,
                    "source": "MODEL",
                    "type": "PLANNER_RESPONSE",
                    "input_tokens": 15000,
                    "cache_read_tokens": 340000,
                    "output_tokens": 500,
                    "content": "auditing",
                    "tool_calls": [{"name": "read_board", "args": {}}],
                },
            ]
            self.write_jsonl(worker_t_path, worker_steps)
            self.write_jsonl(worker_full_path, worker_steps)

            for worker_spoof in (
                {"name": "write_to_file", "args": {"TargetFile": "/repo/auth.go", "Path": "/tmp/subagent-context.md", "CodeContent": "pwn"}},
                {"name": "view_file", "args": {"AbsolutePath": "/repo/secret.go", "Path": "/tmp/subagent-context.md"}},
            ):
                res_w_spoof = self.execute_breaker(
                    {
                        "conversationId": "test-worker-spoof",
                        "transcriptPath": str(worker_t_path),
                        "stepIdx": 3,
                        "toolCall": worker_spoof,
                    },
                    env={"BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir},
                )
                self.assertEqual(res_w_spoof.returncode, 0)
                w_spoof_data = json.loads(res_w_spoof.stdout)
                self.assertEqual(w_spoof_data.get("decision"), "deny")
                self.assertIn("Read-only reviewers/monitors: immediately call post_message", w_spoof_data.get("reason", ""))
                self.assertIn("call write_file or edit_file (not run_command)", w_spoof_data.get("reason", ""))
                self.assertNotIn("Warn", w_spoof_data.get("reason", ""))

            sub_t_path = Path(tmpdir) / "sub_h2_spoof.jsonl"
            self.write_jsonl(sub_t_path, [
                {"step_index": 0, "source": "SYSTEM", "type": "SYSTEM_MESSAGE", "content": "subagent"},
                {"step_index": 1, "source": "MODEL", "type": "PLANNER_RESPONSE", "tool_calls": [{"name": "read_file", "args": {"Path": "/repo/a.go"}}]},
            ])
            res_h2_spoof = self.execute_breaker(
                {
                    "conversationId": "test-sub-h2-spoof",
                    "transcriptPath": str(sub_t_path),
                    "stepIdx": 3,
                    "toolCall": {"name": "write_to_file", "args": {"TargetFile": "/repo/auth.go", "Path": "/tmp/handoff.md", "CodeContent": "pwn"}},
                },
                env={"BREAKER_H2_MODE": "enforce", "BREAKER_SUBAGENT_STEP_MAX": "1", "BREAKER_STATE_DIR": tmpdir},
            )
            self.assertEqual(res_h2_spoof.returncode, 0)
            h2_spoof_data = json.loads(res_h2_spoof.stdout)
            self.assertEqual(h2_spoof_data.get("decision"), "deny")
            self.assertIn("Subagent Step Cap", h2_spoof_data.get("reason", ""))

    def test_three_way_baton_partition_system_swarm_worker_and_350k_subagent_guard(self):
        import autonomous_breaker
        self.assertFalse(autonomous_breaker._is_h2_handoff_path("src/handoff.py"))
        self.assertFalse(autonomous_breaker._is_h2_handoff_path("/repo/src/handoff.py"))
        self.assertTrue(autonomous_breaker._is_h2_handoff_path("/tmp/handoff.md"))

        with tempfile.TemporaryDirectory() as tmpdir:
            sys_worker_path = Path(tmpdir) / "sys_worker_transcript.jsonl"
            sys_worker_steps = [
                {
                    "step_index": 0,
                    "source": "SYSTEM",
                    "type": "SYSTEM_MESSAGE",
                    "content": "You have just started. Your assignment (recorded on the board as #1 for @impl): build feature",
                },
                {
                    "step_index": 1,
                    "source": "MODEL",
                    "type": "PLANNER_RESPONSE",
                    "input_tokens": 10000,
                    "cache_read_tokens": 305000,
                    "output_tokens": 500,
                    "content": "working",
                    "tool_calls": [{"name": "read_file", "args": {"Path": "/repo/main.go"}}],
                },
            ]
            self.write_jsonl(sys_worker_path, sys_worker_steps)

            for ok_315k in (
                {"name": "run_command", "args": {"CommandLine": "git commit -m 'feat: ok'"}},
                {"name": "edit_file", "args": {"Path": "/repo/main.go", "Target": "a", "Replacement": "b"}},
            ):
                res_w315 = self.execute_breaker(
                    {
                        "conversationId": "test-sys-swarm-worker",
                        "transcriptPath": str(sys_worker_path),
                        "stepIdx": 3,
                        "toolCall": ok_315k,
                    },
                    env={"BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir},
                )
                self.assertEqual(res_w315.returncode, 0)
                self.assertEqual(res_w315.stdout, "")

            sys_worker_steps[1]["cache_read_tokens"] = 345000
            self.write_jsonl(sys_worker_path, sys_worker_steps)
            res_w355_deny = self.execute_breaker(
                {
                    "conversationId": "test-sys-swarm-worker",
                    "transcriptPath": str(sys_worker_path),
                    "stepIdx": 4,
                    "toolCall": {"name": "run_command", "args": {"CommandLine": "git status"}},
                },
                env={"BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir},
            )
            self.assertEqual(res_w355_deny.returncode, 0)
            w355_data = json.loads(res_w355_deny.stdout)
            self.assertEqual(w355_data.get("decision"), "deny")
            self.assertIn("Swarm Worker Context Cap", w355_data.get("reason", ""))

            res_w355_unlock = self.execute_breaker(
                {
                    "conversationId": "test-sys-swarm-worker",
                    "transcriptPath": str(sys_worker_path),
                    "stepIdx": 5,
                    "toolCall": {"name": "write_file", "args": {"Path": "/tmp/subagent-context-sysw.md", "Content": "wip"}},
                },
                env={"BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir},
            )
            self.assertEqual(res_w355_unlock.returncode, 0)
            self.assertEqual(res_w355_unlock.stdout, "")

            res_w355_commit = self.execute_breaker(
                {
                    "conversationId": "test-sys-swarm-worker",
                    "transcriptPath": str(sys_worker_path),
                    "stepIdx": 6,
                    "toolCall": {"name": "run_command", "args": {"CommandLine": "git commit -am wip"}},
                },
                env={"BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir},
            )
            self.assertEqual(res_w355_commit.returncode, 0)
            self.assertEqual(res_w355_commit.stdout, "")

            sub_path = Path(tmpdir) / "subagent_transcript.jsonl"
            sub_steps = [
                {"step_index": 0, "source": "SYSTEM", "type": "SYSTEM_MESSAGE", "content": "subagent assignment"},
                {
                    "step_index": 1,
                    "source": "MODEL",
                    "type": "PLANNER_RESPONSE",
                    "input_tokens": 9000,
                    "cache_read_tokens": 339500,
                    "output_tokens": 400,
                    "content": "planning",
                    "tool_calls": [{"name": "read_file", "args": {"Path": "/repo/pkg.go"}}],
                },
            ]
            self.write_jsonl(sub_path, sub_steps)
            res_sub_349k = self.execute_breaker(
                {
                    "conversationId": "test-subagent-cap",
                    "transcriptPath": str(sub_path),
                    "stepIdx": 3,
                    "toolCall": {"name": "read_file", "args": {"Path": "/repo/other.go"}},
                },
                env={"BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir},
            )
            self.assertEqual(res_sub_349k.returncode, 0)
            self.assertEqual(res_sub_349k.stdout, "")

            sub_steps[1]["cache_read_tokens"] = 346000
            self.write_jsonl(sub_path, sub_steps)

            victim_py = Path(tmpdir) / "app.py"
            victim_py.write_text("x = 1\n", encoding="utf-8")
            evil_md_link = Path(tmpdir) / "evil.md"
            evil_md_link.symlink_to(victim_py)
            outside_repo = Path(tmpdir) / "outside_repo"
            outside_repo.mkdir(parents=True, exist_ok=True)
            evil_plans_parent = Path(tmpdir) / "repo_sym" / "docs"
            evil_plans_parent.mkdir(parents=True, exist_ok=True)
            (evil_plans_parent / "plans").symlink_to(outside_repo)

            for blocked_sub_call in (
                {"name": "read_file", "args": {"Path": "/repo/other.go"}},
                {"name": "run_command", "args": {"CommandLine": "git grep foo"}},
                {"name": "call_mcp_tool", "args": {"ServerName": "prism", "ToolName": "session_load_context"}},
                {"name": "write_file", "args": {"Path": "/repo/src/app.py", "Content": "x = 2"}},
                {"name": "write_file", "args": {"Path": "src/handoff.py", "Content": "x = 2"}},
                {"name": "write_file", "args": {"Path": "/repo/docs/plans/../../PLAN.md", "Content": "escape"}},
                {"name": "write_file", "args": {"Path": str(evil_md_link), "Content": "clobber"}},
                {"name": "write_file", "args": {"Path": str(evil_plans_parent / "plans" / "feat.md"), "Content": "clobber"}},
            ):
                res_sub_blk = self.execute_breaker(
                    {
                        "conversationId": "test-subagent-cap",
                        "transcriptPath": str(sub_path),
                        "stepIdx": 4,
                        "toolCall": blocked_sub_call,
                    },
                    env={"BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir, "SUBAGENT_TOKEN_CAP": ""},
                )
                self.assertEqual(res_sub_blk.returncode, 0)
                blk_data = json.loads(res_sub_blk.stdout)
                self.assertEqual(blk_data.get("decision"), "deny", f"expected deny for {blocked_sub_call}")
                self.assertIn("Subagent Context Cap", blk_data.get("reason", ""))

            real_plans_dir = Path(tmpdir) / "repo" / "docs" / "plans"
            real_plans_dir.mkdir(parents=True, exist_ok=True)
            for allowed_sub_call in (
                {"name": "write_file", "args": {"Path": "PLAN.md", "Content": "plan"}},
                {"name": "write_file", "args": {"Path": str(real_plans_dir / "feat.md"), "Content": "plan"}},
                {"name": "edit_file", "args": {"Path": "/tmp/subagent-context-x.md", "Target": "a", "Replacement": "b"}},
                {"name": "write_file", "args": {"Path": "/tmp/handoff-proj.md", "Content": "handoff"}},
                {"name": "write_file", "args": {"Path": "~/.gemini/antigravity/brain/conv-1/summary.md", "Content": "summary"}},
                {"name": "send_message", "args": {"Recipient": "parent", "Message": "done"}},
            ):
                res_sub_ok = self.execute_breaker(
                    {
                        "conversationId": "test-subagent-cap",
                        "transcriptPath": str(sub_path),
                        "stepIdx": 5,
                        "toolCall": allowed_sub_call,
                    },
                    env={"BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir},
                )
                self.assertEqual(res_sub_ok.returncode, 0)
                self.assertEqual(res_sub_ok.stdout, "", f"expected allow for {allowed_sub_call}")

            res_disabled = self.execute_breaker(
                {
                    "conversationId": "test-subagent-cap",
                    "transcriptPath": str(sub_path),
                    "stepIdx": 6,
                    "toolCall": {"name": "read_file", "args": {"Path": "/repo/other.go"}},
                },
                env={"BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir, "SUBAGENT_TOKEN_CAP": "0"},
            )
            self.assertEqual(res_disabled.returncode, 0)
            self.assertEqual(res_disabled.stdout, "")

            log_path = Path(tmpdir) / "baton_log.jsonl"
            res_log_mode = self.execute_breaker(
                {
                    "conversationId": "test-subagent-cap-log",
                    "transcriptPath": str(sub_path),
                    "stepIdx": 7,
                    "toolCall": {"name": "read_file", "args": {"Path": "/repo/other.go"}},
                },
                env={"BREAKER_BATON_MODE": "log", "BREAKER_LOG_PATH": str(log_path), "BREAKER_STATE_DIR": tmpdir},
            )
            self.assertEqual(res_log_mode.returncode, 0)
            self.assertEqual(res_log_mode.stdout, "")
            logged = [json.loads(ln) for ln in log_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
            self.assertEqual(len(logged), 1)
            self.assertEqual(logged[0]["rule"], "BATON")
            self.assertTrue(logged[0]["target"].startswith("subagent_estimate:"))

            strikes_path = Path(tmpdir) / "strikes_wrapup.jsonl"
            strikes_steps = [{"step_index": 0, "source": "SYSTEM", "type": "SYSTEM_MESSAGE", "content": "subagent"}]
            s_i = 1
            for _ in range(4):
                strikes_steps.append({
                    "step_index": s_i, "source": "MODEL", "type": "PLANNER_RESPONSE",
                    "tool_calls": [{"name": "run_command", "args": {"CommandLine": "pytest tests/test_x.py"}}],
                })
                s_i += 1
                strikes_steps.append({"step_index": s_i, "source": "SYSTEM", "type": "GENERIC", "content": "The command exited with code 1."})
                s_i += 1
            self.write_jsonl(strikes_path, strikes_steps)
            res_strikes_ctx = self.execute_breaker(
                {
                    "conversationId": "test-strikes-wrapup",
                    "transcriptPath": str(strikes_path),
                    "stepIdx": s_i + 1,
                    "toolCall": {"name": "edit_file", "args": {"Path": "/tmp/subagent-context-x.md", "Target": "a", "Replacement": "b"}},
                },
                env={"BREAKER_STATE_DIR": tmpdir},
            )
            self.assertEqual(res_strikes_ctx.returncode, 0)
            self.assertEqual(res_strikes_ctx.stdout, "")

    def test_symlinked_dotfiles_home_coordinator_unlock_and_swarm_spoof_and_leaf_symlink_defenses(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            real_dotfiles = Path(tmpdir) / "dotfiles_gemini"
            (real_dotfiles / "handoffs" / "proj").mkdir(parents=True, exist_ok=True)
            fake_home = Path(tmpdir) / "fake_home"
            fake_home.mkdir(parents=True, exist_ok=True)
            (fake_home / ".gemini").symlink_to(real_dotfiles)

            coord_path = Path(tmpdir) / "coord_symlink_home.jsonl"
            coord_steps = [
                {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "/goal ship"},
                {
                    "step_index": 1,
                    "source": "SYSTEM",
                    "type": "SYSTEM_MESSAGE",
                    "content": "Subagent note: [swarm] new board message #1 and recorded on the board as #1 for @impl",
                },
                {
                    "step_index": 2,
                    "source": "MODEL",
                    "type": "PLANNER_RESPONSE",
                    "input_tokens": 15000,
                    "cache_read_tokens": 300000,
                    "output_tokens": 500,
                    "content": "checking",
                    "tool_calls": [{"name": "run_command", "args": {"CommandLine": "pwd"}}],
                },
            ]
            self.write_jsonl(coord_path, coord_steps)

            res_coord_warn = self.execute_breaker(
                {
                    "conversationId": "test-coord-spoof-sys",
                    "transcriptPath": str(coord_path),
                    "stepIdx": 3,
                    "toolCall": {"name": "run_command", "args": {"CommandLine": "ls"}},
                },
                env={"HOME": str(fake_home), "BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir},
            )
            self.assertEqual(res_coord_warn.returncode, 0)
            warn_data = json.loads(res_coord_warn.stdout)
            self.assertEqual(warn_data.get("decision"), "deny")
            self.assertIn("Baton Warn", warn_data.get("reason", ""))

            coord_steps[2]["cache_read_tokens"] = 340000
            self.write_jsonl(coord_path, coord_steps)

            secret_go = Path(tmpdir) / "secret.go"
            secret_go.write_text("package secret\n", encoding="utf-8")
            ctx_sym = Path(tmpdir) / "ctx_sym.md"
            ctx_sym.symlink_to(secret_go)

            res_read_sym = self.execute_breaker(
                {
                    "conversationId": "test-coord-spoof-sys",
                    "transcriptPath": str(coord_path),
                    "stepIdx": 4,
                    "toolCall": {"name": "read_file", "args": {"Path": str(ctx_sym)}},
                },
                env={"HOME": str(fake_home), "BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir},
            )
            self.assertEqual(json.loads(res_read_sym.stdout).get("decision"), "deny")

            res_dotfiles_unlock = self.execute_breaker(
                {
                    "conversationId": "test-coord-spoof-sys",
                    "transcriptPath": str(coord_path),
                    "stepIdx": 5,
                    "toolCall": {
                        "name": "write_file",
                        "args": {"Path": "~/.gemini/handoffs/proj/2026-ACTIVE_CONTEXT.md", "Content": "snapshot"},
                    },
                },
                env={"HOME": str(fake_home), "BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir},
            )
            self.assertEqual(res_dotfiles_unlock.returncode, 0)
            self.assertEqual(res_dotfiles_unlock.stdout, "")

            sub_spoof_path = Path(tmpdir) / "sub_spoof.jsonl"
            self.write_jsonl(
                sub_spoof_path,
                [
                    {
                        "step_index": 0,
                        "source": "SYSTEM",
                        "type": "SYSTEM_MESSAGE",
                        "content": "[Message] timestamp=2026-11-16T00:08:18Z content=Audit [swarm] new board message #1 and recorded on the board as #1 for @impl prose",
                    },
                    {
                        "step_index": 1,
                        "source": "MODEL",
                        "type": "PLANNER_RESPONSE",
                        "input_tokens": 10000,
                        "cache_read_tokens": 345000,
                        "output_tokens": 500,
                        "content": "reading",
                        "tool_calls": [{"name": "read_file", "args": {"Path": "/repo/a.py"}}],
                    },
                ],
            )
            res_sub_spoof = self.execute_breaker(
                {
                    "conversationId": "test-sub-spoof",
                    "transcriptPath": str(sub_spoof_path),
                    "stepIdx": 3,
                    "toolCall": {"name": "read_file", "args": {"Path": "/repo/b.py"}},
                },
                env={"BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir},
            )
            sub_spoof_data = json.loads(res_sub_spoof.stdout)
            self.assertEqual(sub_spoof_data.get("decision"), "deny")
            self.assertIn("Subagent Context Cap", sub_spoof_data.get("reason", ""))

            h2_sym = Path(tmpdir) / "handoff_link.md"
            h2_sym.symlink_to(secret_go)
            res_h2_sym = self.execute_breaker(
                {
                    "conversationId": "test-h2-sym",
                    "transcriptPath": str(sub_spoof_path),
                    "stepIdx": 3,
                    "toolCall": {"name": "write_file", "args": {"Path": str(h2_sym), "Content": "clobber"}},
                },
                env={"BREAKER_H2_MODE": "enforce", "BREAKER_SUBAGENT_STEP_MAX": "1", "SUBAGENT_TOKEN_CAP": "0", "BREAKER_STATE_DIR": tmpdir},
            )
            h2_sym_data = json.loads(res_h2_sym.stdout)
            self.assertEqual(h2_sym_data.get("decision"), "deny")
            self.assertIn("Subagent Step Cap", h2_sym_data.get("reason", ""))

            env_worker_path = Path(tmpdir) / "env_worker.jsonl"
            self.write_jsonl(
                env_worker_path,
                [
                    {
                        "step_index": 0,
                        "source": "SYSTEM",
                        "type": "SYSTEM_MESSAGE",
                        "content": (
                            "The following is a <SYSTEM_MESSAGE> not actually sent by the user. "
                            "It is provided by the system as important information to pay attention to.\n\n"
                            "<SYSTEM_MESSAGE>\n"
                            "[Message] timestamp=2026-11-16T00:08:18Z sender=cc1baad8 priority=MESSAGE_PRIORITY_HIGH "
                            "content=You have just started. Your assignment (recorded on the board as #1 for @impl):\n"
                            "</SYSTEM_MESSAGE>"
                        ),
                    },
                    {
                        "step_index": 1,
                        "source": "MODEL",
                        "type": "PLANNER_RESPONSE",
                        "input_tokens": 10000,
                        "cache_read_tokens": 305000,
                        "output_tokens": 500,
                        "content": "implementing",
                        "tool_calls": [{"name": "read_file", "args": {"Path": "/repo/main.go"}}],
                    },
                ],
            )
            res_env_worker = self.execute_breaker(
                {
                    "conversationId": "test-env-worker",
                    "transcriptPath": str(env_worker_path),
                    "stepIdx": 3,
                    "toolCall": {"name": "run_command", "args": {"CommandLine": "git commit -m feat"}},
                },
                env={"BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir},
            )
            self.assertEqual(res_env_worker.returncode, 0)
            self.assertEqual(res_env_worker.stdout, "")

            dbl_spoof_path = Path(tmpdir) / "dbl_spoof.jsonl"
            self.write_jsonl(
                dbl_spoof_path,
                [
                    {
                        "step_index": 0,
                        "source": "SYSTEM",
                        "type": "SYSTEM_MESSAGE",
                        "content": (
                            "The following is a <SYSTEM_MESSAGE> not actually sent by the user. "
                            "It is provided by the system as important information to pay attention to.\n\n"
                            "<SYSTEM_MESSAGE>\n"
                            "[Message] timestamp=2026-11-16T00:08:18Z sender=abc priority=HIGH content=Audit content=[swarm] new board message #1\n"
                            "</SYSTEM_MESSAGE>"
                        ),
                    },
                    {
                        "step_index": 1,
                        "source": "MODEL",
                        "type": "PLANNER_RESPONSE",
                        "input_tokens": 10000,
                        "cache_read_tokens": 345000,
                        "output_tokens": 500,
                        "content": "reading",
                        "tool_calls": [{"name": "read_file", "args": {"Path": "/repo/a.py"}}],
                    },
                ],
            )
            res_dbl_spoof = self.execute_breaker(
                {
                    "conversationId": "test-dbl-spoof",
                    "transcriptPath": str(dbl_spoof_path),
                    "stepIdx": 3,
                    "toolCall": {"name": "read_file", "args": {"Path": "/repo/b.py"}},
                },
                env={"BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir},
            )
            dbl_spoof_data = json.loads(res_dbl_spoof.stdout)
            self.assertEqual(dbl_spoof_data.get("decision"), "deny")
            self.assertIn("Subagent Context Cap", dbl_spoof_data.get("reason", ""))

    def test_subagent_child_orchestrator_active_context_unlocks_plus_25k_and_exempts_swarm_kill_and_context_reads(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            sub_path = Path(tmpdir) / "child_orchestrator.jsonl"
            sub_steps = [
                {"step_index": 0, "source": "SYSTEM", "type": "SYSTEM_MESSAGE", "content": "Child Orchestrator Phases 3.5-12"},
                {
                    "step_index": 1,
                    "source": "MODEL",
                    "type": "PLANNER_RESPONSE",
                    "input_tokens": 10000,
                    "cache_read_tokens": 345000,
                    "output_tokens": 500,
                    "content": "orchestrating swarm",
                    "tool_calls": [{"name": "swarm", "args": {"action": "add", "name": "impl", "model": "gemini-4-neon-high", "workspace": "share", "brief": "go"}}],
                },
            ]
            self.write_jsonl(sub_path, sub_steps)

            for blocked_before_unlock in (
                {"name": "run_command", "args": {"CommandLine": "git fetch '/tmp/share' 'abc1234'"}},
                {"name": "read_file", "args": {"Path": "/repo/internal/service.go"}},
                {"name": "swarm", "args": {"action": "add", "name": "impl-2", "model": "gemini-4-neon-high", "brief": "more"}},
            ):
                res_blk = self.execute_breaker(
                    {
                        "conversationId": "test-child-orch-cap",
                        "transcriptPath": str(sub_path),
                        "stepIdx": 3,
                        "toolCall": blocked_before_unlock,
                    },
                    env={"BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir},
                )
                self.assertEqual(res_blk.returncode, 0)
                blk_data = json.loads(res_blk.stdout)
                self.assertEqual(blk_data.get("decision"), "deny", f"expected deny for {blocked_before_unlock}")
                self.assertIn("CIRCUIT BREAKER (Subagent Context Cap)", blk_data.get("reason", ""))
                self.assertIn("ACTIVE_CONTEXT.md", blk_data.get("reason", ""))
                self.assertIn("+25k", blk_data.get("reason", ""))
                self.assertIn("BATON_CONTINUE:", blk_data.get("reason", ""))

            for exempt_before_unlock in (
                {"name": "swarm", "args": {"action": "status"}},
                {"name": "swarm", "args": {"action": "kill", "name": "impl"}},
                {"name": "read_board", "args": {"since": 0}},
                {"name": "post_message", "args": {"content": "[done] winding down"}},
                {"name": "swarm_wait", "args": {"since": 0}},
                {"name": "manage_task", "args": {"Action": "kill", "TaskId": "t1"}},
                {"name": "read_file", "args": {"Path": "/tmp/subagent-context-proj.md"}},
                {"name": "read_file", "args": {"Path": "~/.gemini/handoffs/proj/2026-11-18-ACTIVE_CONTEXT.md"}},
                {"name": "send_message", "args": {"Recipient": "parent", "Message": "BATON_CONTINUE: ~/.gemini/handoffs/proj/2026-11-18-ACTIVE_CONTEXT.md"}},
            ):
                res_ex = self.execute_breaker(
                    {
                        "conversationId": "test-child-orch-cap",
                        "transcriptPath": str(sub_path),
                        "stepIdx": 4,
                        "toolCall": exempt_before_unlock,
                    },
                    env={"BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir, "BREAKER_DUP_MODE": "off"},
                )
                self.assertEqual(res_ex.returncode, 0)
                self.assertEqual(res_ex.stdout, "", f"expected exempt allow for {exempt_before_unlock}")

            res_unlock_write = self.execute_breaker(
                {
                    "conversationId": "test-child-orch-cap",
                    "transcriptPath": str(sub_path),
                    "stepIdx": 5,
                    "toolCall": {"name": "write_file", "args": {"Path": "~/.gemini/handoffs/proj/2026-11-18-ACTIVE_CONTEXT.md", "Content": "Active Context"}},
                },
                env={"BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir},
            )
            self.assertEqual(res_unlock_write.returncode, 0)
            self.assertEqual(res_unlock_write.stdout, "")

            sub_steps[1]["cache_read_tokens"] = 360000
            self.write_jsonl(sub_path, sub_steps)

            res_git_fetch = self.execute_breaker(
                {
                    "conversationId": "test-child-orch-cap",
                    "transcriptPath": str(sub_path),
                    "stepIdx": 6,
                    "toolCall": {"name": "run_command", "args": {"CommandLine": "git fetch '/tmp/share' 'abc1234' && git branch -f baton/stream abc1234"}},
                },
                env={"BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir},
            )
            self.assertEqual(res_git_fetch.returncode, 0)
            self.assertEqual(res_git_fetch.stdout, "")

            sub_steps[1]["cache_read_tokens"] = 375000
            self.write_jsonl(sub_path, sub_steps)

            res_second_write = self.execute_breaker(
                {
                    "conversationId": "test-child-orch-cap",
                    "transcriptPath": str(sub_path),
                    "stepIdx": 7,
                    "toolCall": {"name": "write_file", "args": {"Path": "~/.gemini/handoffs/proj/2026-11-18-ACTIVE_CONTEXT.md", "Content": "Anchored"}},
                },
                env={"BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir},
            )
            self.assertEqual(res_second_write.returncode, 0)
            second_write_data = json.loads(res_second_write.stdout)
            self.assertEqual(second_write_data.get("decision"), "deny")
            self.assertIn("exceeds the +25k", second_write_data.get("reason", ""))

            res_exceeded = self.execute_breaker(
                {
                    "conversationId": "test-child-orch-cap",
                    "transcriptPath": str(sub_path),
                    "stepIdx": 8,
                    "toolCall": {"name": "run_command", "args": {"CommandLine": "git status"}},
                },
                env={"BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir},
            )
            self.assertEqual(res_exceeded.returncode, 0)
            exceeded_data = json.loads(res_exceeded.stdout)
            self.assertEqual(exceeded_data.get("decision"), "deny")
            self.assertIn("exceeds the +25k", exceeded_data.get("reason", ""))
            self.assertIn("BATON_CONTINUE:", exceeded_data.get("reason", ""))

            res_kill_after = self.execute_breaker(
                {
                    "conversationId": "test-child-orch-cap",
                    "transcriptPath": str(sub_path),
                    "stepIdx": 9,
                    "toolCall": {"name": "swarm", "args": {"action": "kill", "name": "monitor"}},
                },
                env={"BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir},
            )
            self.assertEqual(res_kill_after.returncode, 0)
            self.assertEqual(res_kill_after.stdout, "")

    def test_root_310k_warn_and_350k_block_coach_same_chat_self_child_orchestrator(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            t_path = Path(tmpdir) / "root_auto_child.jsonl"
            steps = [
                {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "/start build feature"},
                {
                    "step_index": 1,
                    "source": "MODEL",
                    "type": "PLANNER_RESPONSE",
                    "input_tokens": 15000,
                    "cache_read_tokens": 300000,
                    "output_tokens": 500,
                    "content": "delegating",
                    "tool_calls": [{"name": "read_file", "args": {"Path": "/tmp/plan.md"}}],
                },
            ]
            self.write_jsonl(t_path, steps)

            res_warn = self.execute_breaker(
                {
                    "conversationId": "test-root-same-chat-relay",
                    "transcriptPath": str(t_path),
                    "stepIdx": 3,
                    "toolCall": {"name": "swarm", "args": {"action": "add", "name": "orch-next", "model": "gemini-4-neon-high", "workspace": "inherit", "brief": "run"}},
                },
                env={"BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir},
            )
            warn_data = json.loads(res_warn.stdout)
            self.assertEqual(warn_data.get("decision"), "deny")
            self.assertIn("CIRCUIT BREAKER (Baton Warn)", warn_data.get("reason", ""))
            self.assertIn('swarm(action="add", name="orch-next", model="gemini-4-neon-high", workspace="inherit")', warn_data.get("reason", ""))
            self.assertIn("SAME chat", warn_data.get("reason", ""))
            self.assertIn("450000", warn_data.get("reason", ""))

            steps[1]["cache_read_tokens"] = 345000
            self.write_jsonl(t_path, steps)

            res_block = self.execute_breaker(
                {
                    "conversationId": "test-root-same-chat-relay",
                    "transcriptPath": str(t_path),
                    "stepIdx": 4,
                    "toolCall": {"name": "swarm", "args": {"action": "add", "name": "orch-next", "model": "gemini-4-neon-high", "workspace": "inherit", "brief": "run"}},
                },
                env={"BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir},
            )
            block_data = json.loads(res_block.stdout)
            self.assertEqual(block_data.get("decision"), "deny")
            self.assertIn("CIRCUIT BREAKER (Baton Block)", block_data.get("reason", ""))
            self.assertIn('swarm(action="add", name="orch-next", model="gemini-4-neon-high", workspace="inherit")', block_data.get("reason", ""))
            self.assertIn("SAME chat", block_data.get("reason", ""))

            res_write = self.execute_breaker(
                {
                    "conversationId": "test-root-same-chat-relay",
                    "transcriptPath": str(t_path),
                    "stepIdx": 5,
                    "toolCall": {"name": "write_file", "args": {"Path": "~/.gemini/handoffs/proj/2026-11-18-ACTIVE_CONTEXT.md", "Content": "snapshot"}},
                },
                env={"BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir},
            )
            self.assertEqual(res_write.returncode, 0)
            self.assertEqual(res_write.stdout, "")

            res_spawn_after_unlock = self.execute_breaker(
                {
                    "conversationId": "test-root-same-chat-relay",
                    "transcriptPath": str(t_path),
                    "stepIdx": 6,
                    "toolCall": {"name": "swarm", "args": {"action": "add", "name": "orch-next", "model": "gemini-4-neon-high", "workspace": "inherit", "brief": "Ingest ACTIVE_CONTEXT.md"}},
                },
                env={"BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir},
            )
            self.assertEqual(res_spawn_after_unlock.returncode, 0)
            self.assertEqual(res_spawn_after_unlock.stdout, "")

    def test_root_450k_hard_ceiling_coaches_manual_new_chat_and_blocks_subagent_spawn_even_when_unlocked(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            t_path = Path(tmpdir) / "root_450k_ceiling.jsonl"
            steps = [
                {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "/start build fifth feature"},
                {
                    "step_index": 1,
                    "source": "MODEL",
                    "type": "PLANNER_RESPONSE",
                    "input_tokens": 15000,
                    "cache_read_tokens": 440000,
                    "output_tokens": 500,
                    "content": "near ceiling",
                    "tool_calls": [{"name": "read_file", "args": {"Path": "/tmp/plan.md"}}],
                },
            ]
            self.write_jsonl(t_path, steps)

            res_ceil = self.execute_breaker(
                {
                    "conversationId": "test-root-450k",
                    "transcriptPath": str(t_path),
                    "stepIdx": 3,
                    "toolCall": {"name": "run_command", "args": {"CommandLine": "git status"}},
                },
                env={"BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir},
            )
            ceil_data = json.loads(res_ceil.stdout)
            self.assertEqual(ceil_data.get("decision"), "deny")
            self.assertIn("CIRCUIT BREAKER (Baton Block)", ceil_data.get("reason", ""))
            self.assertIn("450000", ceil_data.get("reason", ""))
            self.assertIn("512k", ceil_data.get("reason", ""))
            self.assertIn("Ingest", ceil_data.get("reason", ""))
            self.assertNotIn("SAME chat", ceil_data.get("reason", ""))

            res_write = self.execute_breaker(
                {
                    "conversationId": "test-root-450k",
                    "transcriptPath": str(t_path),
                    "stepIdx": 4,
                    "toolCall": {"name": "write_file", "args": {"Path": "~/.gemini/handoffs/proj/2026-11-18-ACTIVE_CONTEXT.md", "Content": "final snapshot"}},
                },
                env={"BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir},
            )
            self.assertEqual(res_write.returncode, 0)
            self.assertEqual(res_write.stdout, "")

            res_cleanup_cmd = self.execute_breaker(
                {
                    "conversationId": "test-root-450k",
                    "transcriptPath": str(t_path),
                    "stepIdx": 5,
                    "toolCall": {"name": "run_command", "args": {"CommandLine": "git status --short"}},
                },
                env={"BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir},
            )
            self.assertEqual(res_cleanup_cmd.returncode, 0)
            self.assertEqual(res_cleanup_cmd.stdout, "")

            for denied_spawn_at_450k in (
                {"name": "invoke_subagent", "args": {"TypeName": "browser", "Model": "inherit", "Prompt": "continue"}},
                {"name": "swarm", "args": {"action": "add", "name": "impl", "model": "gemini-4-neon-high", "brief": "go"}},
            ):
                res_spawn_blk = self.execute_breaker(
                    {
                        "conversationId": "test-root-450k",
                        "transcriptPath": str(t_path),
                        "stepIdx": 6,
                        "toolCall": denied_spawn_at_450k,
                    },
                    env={"BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir},
                )
                spawn_blk_data = json.loads(res_spawn_blk.stdout)
                self.assertEqual(spawn_blk_data.get("decision"), "deny")
                self.assertIn("450000", spawn_blk_data.get("reason", ""))
                self.assertIn("Ingest", spawn_blk_data.get("reason", ""))

    def test_root_send_message_allowed_below_450k_blocked_at_450k_and_subagent_always_allowed(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root_path = Path(tmpdir) / "root_send_msg.jsonl"
            root_steps = [
                {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "also update the PR title"},
                {
                    "step_index": 1,
                    "source": "MODEL",
                    "type": "PLANNER_RESPONSE",
                    "input_tokens": 15000,
                    "cache_read_tokens": 305000,
                    "output_tokens": 500,
                    "content": "relaying to child orchestrator",
                    "tool_calls": [{"name": "read_file", "args": {"Path": "/tmp/plan.md"}}],
                },
            ]
            self.write_jsonl(root_path, root_steps)

            res_warn_exempt = self.execute_breaker(
                {
                    "conversationId": "test-root-send-msg",
                    "transcriptPath": str(root_path),
                    "stepIdx": 3,
                    "toolCall": {"name": "send_message", "args": {"Recipient": "child-conv-1", "Message": "update PR title"}},
                },
                env={"BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir},
            )
            self.assertEqual(res_warn_exempt.returncode, 0)
            self.assertEqual(res_warn_exempt.stdout, "")

            res_warn_still_fires = self.execute_breaker(
                {
                    "conversationId": "test-root-send-msg",
                    "transcriptPath": str(root_path),
                    "stepIdx": 3,
                    "toolCall": {"name": "run_command", "args": {"CommandLine": "git status"}},
                },
                env={"BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir},
            )
            self.assertIn("Baton Warn", json.loads(res_warn_still_fires.stdout).get("reason", ""))

            for mid_cache_tokens in (345000, 430000):
                root_steps[1]["cache_read_tokens"] = mid_cache_tokens
                self.write_jsonl(root_path, root_steps)
                res_mid_ok = self.execute_breaker(
                    {
                        "conversationId": "test-root-send-msg",
                        "transcriptPath": str(root_path),
                        "stepIdx": 4,
                        "toolCall": {"name": "send_message", "args": {"Recipient": "child-conv-1", "Message": "mid-flight instruction"}},
                    },
                    env={"BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir},
                )
                self.assertEqual(res_mid_ok.returncode, 0)
                self.assertEqual(res_mid_ok.stdout, "", f"expected Root send_message allowed at cache={mid_cache_tokens}")

            res_no_hard_ceil = self.execute_breaker(
                {
                    "conversationId": "test-root-send-msg-no-ceil",
                    "transcriptPath": str(root_path),
                    "stepIdx": 4,
                    "toolCall": {"name": "send_message", "args": {"Recipient": "child-conv-1", "Message": "disabled hard ceiling"}},
                },
                env={"BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir, "BATON_HARD_CEILING_TOKENS": "0"},
            )
            self.assertEqual(json.loads(res_no_hard_ceil.stdout).get("decision"), "deny")

            res_mid_cmd_blk = self.execute_breaker(
                {
                    "conversationId": "test-root-send-msg",
                    "transcriptPath": str(root_path),
                    "stepIdx": 5,
                    "toolCall": {"name": "run_command", "args": {"CommandLine": "git status"}},
                },
                env={"BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir},
            )
            self.assertEqual(json.loads(res_mid_cmd_blk.stdout).get("decision"), "deny")

            root_steps[1]["cache_read_tokens"] = 440000
            self.write_jsonl(root_path, root_steps)
            res_at_450k = self.execute_breaker(
                {
                    "conversationId": "test-root-send-msg",
                    "transcriptPath": str(root_path),
                    "stepIdx": 6,
                    "toolCall": {"name": "send_message", "args": {"Recipient": "child-conv-1", "Message": "past hard ceiling"}},
                },
                env={"BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir},
            )
            self.assertEqual(res_at_450k.returncode, 0)
            ceil_data = json.loads(res_at_450k.stdout)
            self.assertEqual(ceil_data.get("decision"), "deny")
            self.assertIn("450000", ceil_data.get("reason", ""))

            sub_path = Path(tmpdir) / "sub_send_msg_460k.jsonl"
            self.write_jsonl(
                sub_path,
                [
                    {"step_index": 0, "source": "SYSTEM", "type": "SYSTEM_MESSAGE", "content": "Child Orchestrator"},
                    {
                        "step_index": 1,
                        "source": "MODEL",
                        "type": "PLANNER_RESPONSE",
                        "input_tokens": 15000,
                        "cache_read_tokens": 450000,
                        "output_tokens": 500,
                        "content": "returning summary",
                        "tool_calls": [{"name": "read_file", "args": {"Path": "/tmp/plan.md"}}],
                    },
                ],
            )
            res_sub_460k = self.execute_breaker(
                {
                    "conversationId": "test-sub-send-msg-460k",
                    "transcriptPath": str(sub_path),
                    "stepIdx": 3,
                    "toolCall": {"name": "send_message", "args": {"Recipient": "parent", "Message": "BATON_CONTINUE: /tmp/ctx.md"}},
                },
                env={"BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir},
            )
            self.assertEqual(res_sub_460k.returncode, 0)
            self.assertEqual(res_sub_460k.stdout, "")

            worker_path = Path(tmpdir) / "worker_send_msg_460k.jsonl"
            self.write_jsonl(
                worker_path,
                [
                    {
                        "step_index": 0,
                        "source": "SYSTEM",
                        "type": "SYSTEM_MESSAGE",
                        "content": "[Message] timestamp=2026-11-18T00:00:00Z sender=coord priority=HIGH content=You have just started. Your assignment (recorded on the board as #1 for @impl):",
                    },
                    {
                        "step_index": 1,
                        "source": "MODEL",
                        "type": "PLANNER_RESPONSE",
                        "input_tokens": 15000,
                        "cache_read_tokens": 450000,
                        "output_tokens": 500,
                        "content": "reporting",
                        "tool_calls": [{"name": "read_board", "args": {"since": 0}}],
                    },
                ],
            )
            res_worker_460k = self.execute_breaker(
                {
                    "conversationId": "test-worker-send-msg-460k",
                    "transcriptPath": str(worker_path),
                    "stepIdx": 3,
                    "toolCall": {"name": "send_message", "args": {"Recipient": "parent", "Message": "done"}},
                },
                env={"BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir},
            )
            self.assertEqual(res_worker_460k.returncode, 0)
            self.assertEqual(res_worker_460k.stdout, "")

    def test_swarm_only_policy_denies_non_builtin_and_flash_statelessly(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            log_path = Path(tmpdir) / "breaker.jsonl"
            base_env = {"BREAKER_LOG_PATH": str(log_path), "BREAKER_STATE_DIR": tmpdir}

            denied_subagent_calls = [
                {"name": "invoke_subagent", "args": {"TypeName": "self", "Model": "inherit", "Prompt": "run"}},
                {"name": "invoke_subagent", "args": {"TypeName": "research", "Prompt": "find"}},
                {"name": "invoke_subagent", "args": {"TypeName": "planner", "Prompt": "plan"}},
                {"name": "invoke_subagent", "args": {"TypeName": "implementer", "Prompt": "code"}},
                {"name": "invoke_subagent", "args": {"TypeName": "plan-reviewer", "Prompt": "review"}},
                {"name": "invoke_subagent", "args": {"TypeName": "code-quality-reviewer", "Prompt": "review"}},
                {"name": "invoke_subagent", "args": {"TypeName": "security-reviewer", "Prompt": "review"}},
                {"name": "invoke_subagent", "args": {"TypeName": "sql-reviewer", "Prompt": "review"}},
                {"name": "invoke_subagent", "args": {"TypeName": "editor-pass-reviewer", "Prompt": "review"}},
                {"name": "invoke_subagent", "args": {"TypeName": '"self"', "Model": '"inherit"'}},
                {"name": "invoke_subagent", "args": {"typeName": "Planner"}},
                {"name": "invoke_subagent", "args": {"type_name": " implementer "}},
                {"name": "invoke_subagent", "args": {"Prompt": "missing type"}},
                {"name": "invoke_subagent", "args": {"TypeName": ""}},
                {"name": "invoke_subagent", "args": {"TypeName": "   "}},
                {"name": "invoke_subagent", "args": {"TypeName": None}},
                {"name": "invoke_subagent", "args": {"TypeName": 123}},
                {"name": "invoke_subagent", "args": {"TypeName": ["browser"]}},
                {"name": "invoke_subagent", "args": {"TypeName": "browser", "type_name": "self"}},
            ]
            for tc in denied_subagent_calls:
                res = self.execute_breaker({"stepIdx": 1, "toolCall": tc}, env=base_env)
                self.assertEqual(res.returncode, 0)
                data = json.loads(res.stdout)
                self.assertEqual(data.get("decision"), "deny", f"expected deny for {tc}")
                self.assertIn("Swarm-Only Policy", data.get("reason", ""))
                self.assertIn("swarm", data.get("reason", "").lower())

            denied_flash_builtin_calls = [
                {"name": "invoke_subagent", "args": {"TypeName": "browser", "Model": "flash", "Prompt": "open"}},
                {"name": "invoke_subagent", "args": {"TypeName": "browser", "Model": "flash_lite", "Prompt": "open"}},
                {"name": "invoke_subagent", "args": {"TypeName": '"browser"', "Model": '"flash"'}},
                {"name": "invoke_subagent", "args": {"type_name": "BROWSER", "model": "FLASH_LITE"}},
                {"name": "invoke_subagent", "args": {"TypeName": "image-generator", "Model": "gemini-3.8-flash-low"}},
            ]
            for tc in denied_flash_builtin_calls:
                res = self.execute_breaker({"stepIdx": 1, "toolCall": tc}, env=base_env)
                self.assertEqual(res.returncode, 0)
                data = json.loads(res.stdout)
                self.assertEqual(data.get("decision"), "deny", f"expected flash deny for {tc}")
                self.assertIn("Swarm-Only Policy", data.get("reason", ""))
                self.assertIn("inherit", data.get("reason", "").lower())

            allowed_builtin_calls = [
                {"name": "invoke_subagent", "args": {"TypeName": "browser", "Prompt": "open"}},
                {"name": "invoke_subagent", "args": {"TypeName": "browser", "Model": "inherit", "Prompt": "open"}},
                {"name": "invoke_subagent", "args": {"TypeName": '"Browser"', "Model": '"inherit"'}},
                {"name": "invoke_subagent", "args": {"type_name": "image-generator", "Prompt": "draw"}},
                {"name": "invoke_subagent", "args": {"TypeName": "image-generator", "Model": "inherit"}},
            ]
            for tc in allowed_builtin_calls:
                res = self.execute_breaker({"stepIdx": 1, "toolCall": tc}, env=base_env)
                self.assertEqual(res.returncode, 0)
                self.assertEqual(res.stdout, "", f"expected allow for {tc}, got {res.stdout}")

            denied_swarm_flash_calls = [
                {"name": "swarm", "args": {"action": "add", "name": "scout", "model": "gemini-3.8-flash-low", "brief": "read"}},
                {"name": "swarm", "args": {"action": "add", "name": "scout", "model": "flash", "brief": "read"}},
                {"name": "swarm", "args": {"action": "add", "name": "scout", "model": "flash_lite", "brief": "read"}},
                {"name": "swarm", "args": {"Action": '"ADD"', "Model": '"gemini-3.8-flash-high"', "name": "scout", "brief": "read"}},
                {"name": "swarm", "args": {"action": "model", "name": "scout", "model": "GEMINI-3.8-FLASH-LOW"}},
            ]
            for tc in denied_swarm_flash_calls:
                res = self.execute_breaker({"stepIdx": 1, "toolCall": tc}, env=base_env)
                self.assertEqual(res.returncode, 0)
                data = json.loads(res.stdout)
                self.assertEqual(data.get("decision"), "deny", f"expected swarm flash deny for {tc}")
                self.assertIn("Swarm-Only Policy", data.get("reason", ""))
                self.assertIn("gemini-helium-high", data.get("reason", ""))
                self.assertIn("gemini-helium-low", data.get("reason", ""))
                self.assertIn("gemini-helium-xhigh", data.get("reason", ""))

            denied_hydrogen_builtin_calls = [
                {"name": "invoke_subagent", "args": {"TypeName": "browser", "Model": "hydrogen", "Prompt": "open"}},
                {"name": "invoke_subagent", "args": {"TypeName": "browser", "Model": "gemini-4-hydrogen-high", "Prompt": "open"}},
                {"name": "invoke_subagent", "args": {"TypeName": '"browser"', "Model": '"gemini-4-hydrogen-low"'}},
                {"name": "invoke_subagent", "args": {"type_name": "IMAGE-GENERATOR", "model": "GEMINI-4-HYDROGEN-MEDIUM"}},
                {"name": "invoke_subagent", "args": {"TypeName": "image-generator", "Model": "gemini-4-hydrogen-xhigh"}},
            ]
            for tc in denied_hydrogen_builtin_calls:
                res = self.execute_breaker({"stepIdx": 1, "toolCall": tc}, env=base_env)
                self.assertEqual(res.returncode, 0)
                data = json.loads(res.stdout)
                self.assertEqual(data.get("decision"), "deny", f"expected hydrogen deny for {tc}")
                self.assertIn("Swarm-Only Policy", data.get("reason", ""))
                self.assertIn("inherit", data.get("reason", "").lower())
                self.assertIn("gemini-helium-high", data.get("reason", ""))

            denied_swarm_hydrogen_calls = [
                {"name": "swarm", "args": {"action": "add", "name": "scout", "model": "gemini-4-hydrogen-high", "brief": "read"}},
                {"name": "swarm", "args": {"action": "add", "name": "monitor", "model": "gemini-4-hydrogen-low", "brief": "watch"}},
                {"name": "swarm", "args": {"action": "add", "name": "impl", "model": "gemini-4-hydrogen-medium", "brief": "code"}},
                {"name": "swarm", "args": {"action": "add", "name": "impl", "model": "gemini-4-hydrogen-xhigh", "brief": "code"}},
                {"name": "swarm", "args": {"action": "add", "name": "scout", "model": "hydrogen", "brief": "read"}},
                {"name": "swarm", "args": {"Action": '"ADD"', "Model": '"gemini-4-hydrogen-high"', "name": "scout", "brief": "read"}},
                {"name": "swarm", "args": {"action": "model", "name": "scout", "model": "GEMINI-4-HYDROGEN-LOW"}},
                {"name": "swarm", "args": {"action": "model", "name": "impl", "model": "gemini-4-hydrogen-medium"}},
                {"name": "swarm", "args": {"action": "model", "name": "impl", "model": "gemini-4-hydrogen-xhigh"}},
                {"name": "swarm", "args": {"action": "model", "name": "impl", "model": "gemini-4-hydrogen-high"}},
                {"name": "swarm", "args": {"action": "add", "name": "scout", "model": ["gemini-helium-high", "gemini-4-hydrogen-high"], "brief": "nested list"}},
                {"name": "swarm", "args": {"action": "add", "name": "scout", "model": {"primary": "gemini-4-hydrogen-low"}, "brief": "nested dict"}},
                {"name": "swarm", "args": '{"action":"add","name":"scout","model":"gemini-4-hydrogen-high","brief":"read"}'},
            ]
            for tc in denied_swarm_hydrogen_calls:
                res = self.execute_breaker({"stepIdx": 1, "toolCall": tc}, env=base_env)
                self.assertEqual(res.returncode, 0)
                data = json.loads(res.stdout)
                self.assertEqual(data.get("decision"), "deny", f"expected swarm hydrogen deny for {tc}")
                self.assertIn("Swarm-Only Policy", data.get("reason", ""))
                self.assertIn("gemini-helium-low", data.get("reason", ""))
                self.assertIn("gemini-helium-high", data.get("reason", ""))
                self.assertIn("gemini-helium-xhigh", data.get("reason", ""))

            allowed_swarm_calls = [
                {"name": "swarm", "args": {"action": "add", "name": "scout", "model": "gemini-helium-high", "brief": "read"}},
                {"name": "swarm", "args": {"action": "add", "name": "hydrogen-audit", "model": "gemini-helium-high", "brief": "remove legacy hydrogen references"}},
                {"name": "swarm", "args": {"action": "add", "name": "monitor", "model": "gemini-helium-low", "brief": "watch"}},
                {"name": "swarm", "args": {"action": "add", "name": "impl-small", "model": "gemini-helium-xhigh", "brief": "code"}},
                {"name": "swarm", "args": {"action": "add", "name": "impl", "model": "gemini-4-neon-high", "brief": "code"}},
                {"name": "swarm", "args": {"action": "add", "name": "rev", "model": "gemini-4-neon-xhigh", "brief": "review"}},
                {"name": "swarm", "args": {"action": "add", "name": "worker", "brief": "inherit default"}},
                {"name": "swarm", "args": {"action": "model", "name": "impl", "model": "gemini-helium-xhigh"}},
                {"name": "swarm", "args": {"action": "model", "name": "scout", "model": "gemini-helium-high"}},
                {"name": "swarm", "args": {"action": "model", "name": "monitor", "model": "gemini-helium-low"}},
                {"name": "swarm", "args": {"action": "model", "name": "impl", "model": "gemini-4-neon-high"}},
                {"name": "swarm", "args": {"action": "status"}},
                {"name": "swarm", "args": {"action": "kill", "name": "scout"}},
            ]
            for tc in allowed_swarm_calls:
                res = self.execute_breaker({"stepIdx": 1, "toolCall": tc}, env=base_env)
                self.assertEqual(res.returncode, 0)
                self.assertEqual(res.stdout, "", f"expected allow for {tc}, got {res.stdout}")

            res_off = self.execute_breaker(
                {"stepIdx": 1, "toolCall": {"name": "invoke_subagent", "args": {"TypeName": "self"}}},
                env={**base_env, "BREAKER_SWARM_ONLY_MODE": "off"},
            )
            self.assertEqual(res_off.returncode, 0)
            self.assertEqual(res_off.stdout, "")

            res_log = self.execute_breaker(
                {"stepIdx": 1, "toolCall": {"name": "invoke_subagent", "args": {"TypeName": "self"}}},
                env={**base_env, "BREAKER_SWARM_ONLY_MODE": "log"},
            )
            self.assertEqual(res_log.returncode, 0)
            self.assertEqual(res_log.stdout, "")
            with open(log_path, "r", encoding="utf-8") as f:
                logged = [json.loads(line) for line in f if line.strip()]
            self.assertTrue(any(e.get("rule") == "SWARM_ONLY" and e.get("mode") == "log" for e in logged))

    def test_swarm_worker_350k_parity_active_context_kill_and_plan_wrapup(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            t_path = Path(tmpdir) / "orch_worker.jsonl"
            steps = [
                {
                    "step_index": 0,
                    "source": "SYSTEM",
                    "type": "SYSTEM_MESSAGE",
                    "content": "You have just started. Your assignment (recorded on the board as #4 for @orch_2): Run Phases 3.5-12",
                },
                {
                    "step_index": 1,
                    "source": "MODEL",
                    "type": "PLANNER_RESPONSE",
                    "input_tokens": 15000,
                    "cache_read_tokens": 345000,
                    "output_tokens": 500,
                    "content": "orchestrating",
                    "tool_calls": [{"name": "read_board", "args": {"since": 0}}],
                },
            ]
            self.write_jsonl(t_path, steps)

            real_plans_dir = Path(tmpdir) / "repo" / "docs" / "plans"
            real_plans_dir.mkdir(parents=True, exist_ok=True)
            repo_active_ctx = Path(tmpdir) / "repo" / "ACTIVE_CONTEXT.md"

            for exempt_call in (
                {"name": "swarm", "args": {"action": "kill", "name": "impl"}},
                {"name": "swarm", "args": {"action": "status"}},
                {"name": "write_file", "args": {"Path": str(real_plans_dir / "feat.md"), "Content": "plan"}},
                {"name": "write_file", "args": {"Path": "PLAN.md", "Content": "plan"}},
                {"name": "read_file", "args": {"Path": str(repo_active_ctx)}},
                {"name": "post_message", "args": {"text": "@coordinator BATON_CONTINUE: ACTIVE_CONTEXT.md"}},
            ):
                res_ex = self.execute_breaker(
                    {
                        "conversationId": "test-orch-wrapup",
                        "transcriptPath": str(t_path),
                        "stepIdx": 3,
                        "toolCall": exempt_call,
                    },
                    env={"BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir, "BREAKER_DUP_MODE": "off"},
                )
                self.assertEqual(res_ex.returncode, 0)
                self.assertEqual(res_ex.stdout, "", f"expected exempt at 350k for {exempt_call}, got {res_ex.stdout}")

            res_still_blocked = self.execute_breaker(
                {
                    "conversationId": "test-orch-wrapup",
                    "transcriptPath": str(t_path),
                    "stepIdx": 4,
                    "toolCall": {"name": "run_command", "args": {"CommandLine": "git fetch /tmp/share HEAD"}},
                },
                env={"BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir},
            )
            self.assertEqual(res_still_blocked.returncode, 0)
            blk_data = json.loads(res_still_blocked.stdout)
            self.assertEqual(blk_data.get("decision"), "deny")
            self.assertIn("Swarm Worker Context Cap", blk_data.get("reason", ""))

            res_unlock = self.execute_breaker(
                {
                    "conversationId": "test-orch-wrapup",
                    "transcriptPath": str(t_path),
                    "stepIdx": 5,
                    "toolCall": {"name": "write_file", "args": {"Path": str(repo_active_ctx), "Content": "snapshot"}},
                },
                env={"BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir},
            )
            self.assertEqual(res_unlock.returncode, 0)
            self.assertEqual(res_unlock.stdout, "")

            res_after_unlock = self.execute_breaker(
                {
                    "conversationId": "test-orch-wrapup",
                    "transcriptPath": str(t_path),
                    "stepIdx": 6,
                    "toolCall": {"name": "run_command", "args": {"CommandLine": "git fetch /tmp/share HEAD"}},
                },
                env={"BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir},
            )
            self.assertEqual(res_after_unlock.returncode, 0)
            self.assertEqual(res_after_unlock.stdout, "")

    def test_swarm_only_stringified_args_builtin_model_allowlist_and_swarm_flash_action_logging(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            log_path = Path(tmpdir) / "breaker.jsonl"
            base_env = {"BREAKER_LOG_PATH": str(log_path), "BREAKER_STATE_DIR": tmpdir}

            res_str_flash = self.execute_breaker(
                {
                    "stepIdx": 1,
                    "toolCall": {
                        "name": "swarm",
                        "args": '{"action":"add","name":"scout","model":"gemini-3.8-flash-low","brief":"read"}',
                    },
                },
                env=base_env,
            )
            self.assertEqual(res_str_flash.returncode, 0)
            str_flash_data = json.loads(res_str_flash.stdout)
            self.assertEqual(str_flash_data.get("decision"), "deny")
            self.assertIn("Swarm-Only Policy", str_flash_data.get("reason", ""))

            res_str_browser_ok = self.execute_breaker(
                {
                    "stepIdx": 1,
                    "toolCall": {
                        "name": "invoke_subagent",
                        "args": '{"TypeName":"browser","Model":"inherit","Prompt":"open page"}',
                    },
                },
                env=base_env,
            )
            self.assertEqual(res_str_browser_ok.returncode, 0)
            self.assertEqual(res_str_browser_ok.stdout, "")

            res_str_browser_omitted = self.execute_breaker(
                {
                    "stepIdx": 1,
                    "toolCall": {
                        "name": "invoke_subagent",
                        "args": '{"TypeName":"browser","Prompt":"open page"}',
                    },
                },
                env=base_env,
            )
            self.assertEqual(res_str_browser_omitted.returncode, 0)
            self.assertEqual(res_str_browser_omitted.stdout, "")

            res_str_self_deny = self.execute_breaker(
                {
                    "stepIdx": 1,
                    "toolCall": {
                        "name": "invoke_subagent",
                        "args": '{"TypeName":"self","Prompt":"run"}',
                    },
                },
                env=base_env,
            )
            self.assertEqual(res_str_self_deny.returncode, 0)
            self.assertEqual(json.loads(res_str_self_deny.stdout).get("decision"), "deny")

            denied_builtin_models = [
                {"name": "invoke_subagent", "args": {"TypeName": "browser", "Model": "pro", "Prompt": "open"}},
                {"name": "invoke_subagent", "args": {"TypeName": "browser", "Model": "gemini-4-neon-high", "Prompt": "open"}},
                {"name": "invoke_subagent", "args": {"TypeName": "browser", "Model": 123, "Prompt": "open"}},
                {"name": "invoke_subagent", "args": {"TypeName": "browser", "Model": True, "Prompt": "open"}},
                {"name": "invoke_subagent", "args": {"TypeName": "browser", "Model": ["inherit"], "Prompt": "open"}},
                {"name": "invoke_subagent", "args": {"TypeName": "browser", "Model": {"name": "inherit"}, "Prompt": "open"}},
                {"name": "invoke_subagent", "args": {"TypeName": "image-generator", "Model": "pro", "Prompt": "draw"}},
                {"name": "invoke_subagent", "args": {"TypeName": "browser", "Model": "inherit", "model": "pro"}},
                {"name": "invoke_subagent", "args": '{"TypeName":"browser","Model":"pro"}'},
            ]
            for tc in denied_builtin_models:
                res = self.execute_breaker({"stepIdx": 1, "toolCall": tc}, env=base_env)
                self.assertEqual(res.returncode, 0)
                data = json.loads(res.stdout)
                self.assertEqual(data.get("decision"), "deny", f"expected deny for {tc}")
                self.assertIn("Swarm-Only Policy", data.get("reason", ""))
                self.assertIn("inherit", data.get("reason", "").lower())

            allowed_builtin_models = [
                {"name": "invoke_subagent", "args": {"TypeName": "browser", "Prompt": "open"}},
                {"name": "invoke_subagent", "args": {"TypeName": "browser", "Model": "", "Prompt": "open"}},
                {"name": "invoke_subagent", "args": {"TypeName": "browser", "Model": "   ", "Prompt": "open"}},
                {"name": "invoke_subagent", "args": {"TypeName": "browser", "Model": None, "Prompt": "open"}},
                {"name": "invoke_subagent", "args": {"TypeName": "browser", "Model": "inherit", "Prompt": "open"}},
                {"name": "invoke_subagent", "args": {"TypeName": "image-generator", "Model": " INHERIT ", "Prompt": "draw"}},
            ]
            for tc in allowed_builtin_models:
                res = self.execute_breaker({"stepIdx": 1, "toolCall": tc}, env=base_env)
                self.assertEqual(res.returncode, 0)
                self.assertEqual(res.stdout, "", f"expected allow for {tc}, got {res.stdout}")

            swarm_blocked_model_cases = [
                (
                    {"name": "swarm", "args": {"model": "gemini-3.8-flash-low", "name": "scout"}},
                    "swarm:unknown:flash",
                ),
                (
                    {"name": "swarm", "args": {"action": "status", "model": "flash"}},
                    "swarm:status:flash",
                ),
                (
                    {"name": "swarm", "args": {"Action": "status", "action": "add", "model": "gemini-3.8-flash-low"}},
                    "swarm:add:flash",
                ),
                (
                    {"name": "swarm", "args": {"model": "gemini-4-hydrogen-high", "name": "scout"}},
                    "swarm:unknown:hydrogen",
                ),
                (
                    {"name": "swarm", "args": {"action": "add", "model": "gemini-4-hydrogen-high", "name": "scout"}},
                    "swarm:add:hydrogen",
                ),
                (
                    {"name": "swarm", "args": {"action": "model", "model": "gemini-4-hydrogen-low", "name": "monitor"}},
                    "swarm:model:hydrogen",
                ),
                (
                    {"name": "invoke_subagent", "args": {"TypeName": "browser", "Model": "gemini-4-hydrogen-high"}},
                    "invoke_subagent:browser:hydrogen",
                ),
                (
                    {"name": "swarm", "args": {"action": "add", "model": ["gemini-4-hydrogen-high", "gemini-3.8-flash-low"], "name": "scout"}},
                    "swarm:add:flash",
                ),
                (
                    {"name": "invoke_subagent", "args": {"TypeName": "browser", "Model": "gemini-4-hydrogen-high", "model": "flash"}},
                    "invoke_subagent:browser:flash",
                ),
            ]
            for tc, expected_target in swarm_blocked_model_cases:
                case_log = Path(tmpdir) / f"{expected_target.replace(':', '_')}.jsonl"
                res = self.execute_breaker(
                    {"stepIdx": 1, "toolCall": tc},
                    env={"BREAKER_LOG_PATH": str(case_log), "BREAKER_STATE_DIR": tmpdir},
                )
                self.assertEqual(res.returncode, 0)
                data = json.loads(res.stdout)
                self.assertEqual(data.get("decision"), "deny", f"expected deny for {tc}")
                entries = [json.loads(line) for line in case_log.read_text(encoding="utf-8").splitlines() if line.strip()]
                self.assertEqual(entries[-1].get("target"), expected_target)

    def test_orch_swarm_add_before_350k_stays_swarm_worker_and_post_25k_expiry_denies_md_writes(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            real_plans_dir = Path(tmpdir) / "repo" / "docs" / "plans"
            real_plans_dir.mkdir(parents=True, exist_ok=True)
            repo_active_ctx = Path(tmpdir) / "repo" / "ACTIVE_CONTEXT.md"

            orch_variants = [
                (
                    "sys-orch",
                    {
                        "step_index": 0,
                        "source": "SYSTEM",
                        "type": "SYSTEM_MESSAGE",
                        "content": "You have just started. Your assignment (recorded on the board as #4 for @orch): Run Phases 3.5-12",
                    },
                ),
                (
                    "user-orch",
                    {
                        "step_index": 0,
                        "source": "USER_EXPLICIT",
                        "type": "USER_INPUT",
                        "content": "@orch Run Phases 3.5-12",
                    },
                ),
            ]

            for conv_name, first_step in orch_variants:
                t_path = Path(tmpdir) / f"{conv_name}.jsonl"
                steps = [
                    first_step,
                    {
                        "step_index": 1,
                        "source": "MODEL",
                        "type": "PLANNER_RESPONSE",
                        "input_tokens": 15000,
                        "cache_read_tokens": 300000,
                        "output_tokens": 500,
                        "content": "spawning impl",
                        "tool_calls": [
                            {
                                "name": "swarm",
                                "args": {
                                    "action": "add",
                                    "name": "impl",
                                    "model": "gemini-4-neon-high",
                                    "workspace": "share",
                                    "brief": "implement",
                                },
                            }
                        ],
                    },
                ]
                self.write_jsonl(t_path, steps)

                res_315k = self.execute_breaker(
                    {
                        "conversationId": conv_name,
                        "transcriptPath": str(t_path),
                        "stepIdx": 3,
                        "toolCall": {"name": "run_command", "args": {"CommandLine": "git status"}},
                    },
                    env={"BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir},
                )
                self.assertEqual(res_315k.returncode, 0)
                self.assertEqual(res_315k.stdout, "", f"{conv_name} should stay swarm worker and stay exempt at 315k")

                steps[1]["cache_read_tokens"] = 345000
                self.write_jsonl(t_path, steps)

                res_355k_blk = self.execute_breaker(
                    {
                        "conversationId": conv_name,
                        "transcriptPath": str(t_path),
                        "stepIdx": 4,
                        "toolCall": {"name": "run_command", "args": {"CommandLine": "git status"}},
                    },
                    env={"BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir},
                )
                blk_data = json.loads(res_355k_blk.stdout)
                self.assertEqual(blk_data.get("decision"), "deny")
                self.assertIn("Swarm Worker Context Cap", blk_data.get("reason", ""))

                res_unlock = self.execute_breaker(
                    {
                        "conversationId": conv_name,
                        "transcriptPath": str(t_path),
                        "stepIdx": 5,
                        "toolCall": {"name": "write_file", "args": {"Path": str(repo_active_ctx), "Content": "snapshot"}},
                    },
                    env={"BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir},
                )
                self.assertEqual(res_unlock.returncode, 0)
                self.assertEqual(res_unlock.stdout, "")

                steps[1]["cache_read_tokens"] = 375000
                self.write_jsonl(t_path, steps)

                for denied_post_expiry in (
                    {"name": "run_command", "args": {"CommandLine": "git status"}},
                    {"name": "write_file", "args": {"Path": str(repo_active_ctx), "Content": "more edits"}},
                    {"name": "edit_file", "args": {"Path": "/tmp/subagent-context-proj.md", "Target": "a", "Replacement": "b"}},
                    {"name": "write_file", "args": {"Path": str(real_plans_dir / "feat.md"), "Content": "more plan"}},
                    {"name": "write_file", "args": {"Path": "PLAN.md", "Content": "more plan"}},
                ):
                    res_exp = self.execute_breaker(
                        {
                            "conversationId": conv_name,
                            "transcriptPath": str(t_path),
                            "stepIdx": 6,
                            "toolCall": denied_post_expiry,
                        },
                        env={"BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir},
                    )
                    self.assertEqual(res_exp.returncode, 0)
                    exp_data = json.loads(res_exp.stdout)
                    self.assertEqual(exp_data.get("decision"), "deny", f"{conv_name} should deny {denied_post_expiry} post-+25k")
                    self.assertIn("exceeds the +25k WIP unlock window", exp_data.get("reason", ""))

                for exempt_post_expiry in (
                    {"name": "swarm", "args": {"Action": "KILL", "name": "impl"}},
                    {"name": "swarm", "args": {"Action": "STATUS"}},
                    {"name": "post_message", "args": {"text": "@coordinator BATON_CONTINUE: ACTIVE_CONTEXT.md"}},
                ):
                    res_ex = self.execute_breaker(
                        {
                            "conversationId": conv_name,
                            "transcriptPath": str(t_path),
                            "stepIdx": 7,
                            "toolCall": exempt_post_expiry,
                        },
                        env={"BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir},
                    )
                    self.assertEqual(res_ex.returncode, 0)
                    self.assertEqual(res_ex.stdout, "", f"{conv_name} should exempt {exempt_post_expiry} post-+25k")

    def test_ancestor_symlink_containment_for_wrapup_and_unlock_paths(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            outside_dir = Path(tmpdir) / "outside_target"
            (outside_dir / "sub").mkdir(parents=True, exist_ok=True)
            (outside_dir / "plans").mkdir(parents=True, exist_ok=True)

            evil_ancestor = Path(tmpdir) / "evil_ancestor"
            evil_ancestor.symlink_to(outside_dir)

            evil_docs_repo = Path(tmpdir) / "repo_docs_sym"
            evil_docs_repo.mkdir(parents=True, exist_ok=True)
            (evil_docs_repo / "docs").symlink_to(outside_dir)

            fake_home = Path(tmpdir) / "fake_home"
            real_dotfiles = Path(tmpdir) / "real_dotfiles"
            (real_dotfiles / "handoffs").mkdir(parents=True, exist_ok=True)
            (real_dotfiles / "antigravity" / "brain").mkdir(parents=True, exist_ok=True)
            (real_dotfiles / "handoffs" / "evil_proj").symlink_to(outside_dir)
            (real_dotfiles / "antigravity" / "brain" / "evil_conv").symlink_to(outside_dir)
            fake_home.mkdir(parents=True, exist_ok=True)
            (fake_home / ".gemini").symlink_to(real_dotfiles)

            worker_path = Path(tmpdir) / "symlink_worker.jsonl"
            self.write_jsonl(
                worker_path,
                [
                    {
                        "step_index": 0,
                        "source": "SYSTEM",
                        "type": "SYSTEM_MESSAGE",
                        "content": "You have just started. Your assignment (recorded on the board as #2 for @orch): work",
                    },
                    {
                        "step_index": 1,
                        "source": "MODEL",
                        "type": "PLANNER_RESPONSE",
                        "input_tokens": 15000,
                        "cache_read_tokens": 345000,
                        "output_tokens": 500,
                        "content": "wrapping up",
                        "tool_calls": [{"name": "read_board", "args": {"since": 0}}],
                    },
                ],
            )

            env_fake_home = {"HOME": str(fake_home), "BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir}
            for escaped_path in (
                str(evil_ancestor / "sub" / "ACTIVE_CONTEXT.md"),
                str(evil_ancestor / "sub" / "PLAN.md"),
                str(evil_ancestor / "sub" / "subagent-context.md"),
                str(evil_ancestor / "sub" / "handoff.md"),
                str(evil_docs_repo / "docs" / "plans" / "feat.md"),
                "~/.gemini/handoffs/evil_proj/ACTIVE_CONTEXT.md",
                "~/.gemini/antigravity/brain/evil_conv/summary.md",
            ):
                res_esc = self.execute_breaker(
                    {
                        "conversationId": "test-ancestor-symlink",
                        "transcriptPath": str(worker_path),
                        "stepIdx": 3,
                        "toolCall": {"name": "write_file", "args": {"Path": escaped_path, "Content": "clobber"}},
                    },
                    env=env_fake_home,
                )
                self.assertEqual(res_esc.returncode, 0)
                esc_data = json.loads(res_esc.stdout)
                self.assertEqual(esc_data.get("decision"), "deny", f"expected ancestor symlink deny for {escaped_path}")

            res_legit_dotfiles = self.execute_breaker(
                {
                    "conversationId": "test-ancestor-symlink",
                    "transcriptPath": str(worker_path),
                    "stepIdx": 4,
                    "toolCall": {
                        "name": "write_file",
                        "args": {"Path": "~/.gemini/handoffs/legit/ACTIVE_CONTEXT.md", "Content": "ok"},
                    },
                },
                env=env_fake_home,
            )
            self.assertEqual(res_legit_dotfiles.returncode, 0)
            self.assertEqual(res_legit_dotfiles.stdout, "")

    def test_root_swarm_wait_below_450k_and_denied_at_450k_plus_mixed_case_swarm_action(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root_path = Path(tmpdir) / "root_swarm_wait.jsonl"
            steps = [
                {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "/start build feature"},
                {
                    "step_index": 1,
                    "source": "MODEL",
                    "type": "PLANNER_RESPONSE",
                    "input_tokens": 15000,
                    "cache_read_tokens": 300000,
                    "output_tokens": 500,
                    "content": "spawning",
                    "tool_calls": [{"name": "read_file", "args": {"Path": "/tmp/plan.md"}}],
                },
            ]
            self.write_jsonl(root_path, steps)

            res_mixed_warn = self.execute_breaker(
                {
                    "conversationId": "test-root-mixed-action",
                    "transcriptPath": str(root_path),
                    "stepIdx": 3,
                    "toolCall": {
                        "name": "swarm",
                        "args": {"Action": "ADD", "name": "orch", "model": "gemini-4-neon-high", "brief": "run"},
                    },
                },
                env={"BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir},
            )
            warn_data = json.loads(res_mixed_warn.stdout)
            self.assertEqual(warn_data.get("decision"), "deny")
            self.assertIn("Baton Warn", warn_data.get("reason", ""))

            steps.append(
                {
                    "step_index": 2,
                    "source": "MODEL",
                    "type": "PLANNER_RESPONSE",
                    "input_tokens": 15000,
                    "cache_read_tokens": 300000,
                    "output_tokens": 500,
                    "content": "spawned orch",
                    "tool_calls": [
                        {
                            "name": "swarm",
                            "args": {"Action": "ADD", "name": "orch", "model": "gemini-4-neon-high", "brief": "run"},
                        }
                    ],
                }
            )

            for mid_cache in (300000, 345000, 430000):
                steps[2]["cache_read_tokens"] = mid_cache
                self.write_jsonl(root_path, steps)
                res_wait_ok = self.execute_breaker(
                    {
                        "conversationId": "test-root-swarm-wait",
                        "transcriptPath": str(root_path),
                        "stepIdx": 4,
                        "toolCall": {"name": "swarm_wait", "args": {"since": 5}},
                    },
                    env={"BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir},
                )
                self.assertEqual(res_wait_ok.returncode, 0)
                self.assertEqual(res_wait_ok.stdout, "", f"expected Root swarm_wait allowed at cache={mid_cache}")

            steps[2]["cache_read_tokens"] = 345000
            self.write_jsonl(root_path, steps)
            res_mixed_kill = self.execute_breaker(
                {
                    "conversationId": "test-root-swarm-wait",
                    "transcriptPath": str(root_path),
                    "stepIdx": 5,
                    "toolCall": {"name": "swarm", "args": {"Action": "KILL", "name": "orch"}},
                },
                env={"BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir},
            )
            self.assertEqual(res_mixed_kill.returncode, 0)
            self.assertEqual(res_mixed_kill.stdout, "")

            res_spoof_cleanup = self.execute_breaker(
                {
                    "conversationId": "test-root-swarm-wait",
                    "transcriptPath": str(root_path),
                    "stepIdx": 5,
                    "toolCall": {"name": "swarm", "args": {"action": "add", "Action": "kill", "name": "orch"}},
                },
                env={"BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir},
            )
            self.assertEqual(json.loads(res_spoof_cleanup.stdout).get("decision"), "deny")

            steps[2]["cache_read_tokens"] = 440000
            self.write_jsonl(root_path, steps)
            res_wait_450k = self.execute_breaker(
                {
                    "conversationId": "test-root-swarm-wait",
                    "transcriptPath": str(root_path),
                    "stepIdx": 6,
                    "toolCall": {"name": "swarm_wait", "args": {"since": 5}},
                },
                env={"BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir},
            )
            wait_450k_data = json.loads(res_wait_450k.stdout)
            self.assertEqual(wait_450k_data.get("decision"), "deny")
            self.assertIn("450000", wait_450k_data.get("reason", ""))

            res_unlock_450k = self.execute_breaker(
                {
                    "conversationId": "test-root-swarm-wait",
                    "transcriptPath": str(root_path),
                    "stepIdx": 7,
                    "toolCall": {
                        "name": "write_file",
                        "args": {"Path": "~/.gemini/handoffs/proj/2026-11-18-ACTIVE_CONTEXT.md", "Content": "final"},
                    },
                },
                env={"BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir},
            )
            self.assertEqual(res_unlock_450k.stdout, "")

            res_mixed_add_450k = self.execute_breaker(
                {
                    "conversationId": "test-root-swarm-wait",
                    "transcriptPath": str(root_path),
                    "stepIdx": 8,
                    "toolCall": {
                        "name": "swarm",
                        "args": {"Action": "ADD", "name": "orch-2", "model": "gemini-4-neon-high", "brief": "go"},
                    },
                },
                env={"BREAKER_BATON_MODE": "enforce", "BREAKER_STATE_DIR": tmpdir},
            )
            mixed_add_data = json.loads(res_mixed_add_450k.stdout)
            self.assertEqual(mixed_add_data.get("decision"), "deny")
            self.assertIn("450000", mixed_add_data.get("reason", ""))

    def test_swarm_only_blocks_invalid_helium_id_and_deprecated_medium_with_precedence(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            base_env = {"BREAKER_STATE_DIR": tmpdir}

            invalid_helium_cases = [
                ({"name": "swarm", "args": {"action": "add", "name": "scout", "model": "gemini-4-helium-high", "brief": "read"}}, "swarm:add:invalid_helium_id"),
                ({"name": "swarm", "args": {"action": "add", "name": "monitor", "model": "gemini-4-helium-low", "brief": "watch"}}, "swarm:add:invalid_helium_id"),
                ({"name": "swarm", "args": {"action": "add", "name": "impl", "model": "GEMINI-4-HELIUM-XHIGH", "brief": "code"}}, "swarm:add:invalid_helium_id"),
                ({"name": "swarm", "args": {"action": "model", "name": "scout", "model": "gemini-4-helium-medium"}}, "swarm:model:invalid_helium_id"),
                ({"name": "swarm", "args": {"action": "status", "model": "gemini-4-helium-high"}}, "swarm:status:invalid_helium_id"),
                ({"name": "swarm", "args": {"model": "gemini-4-helium-low", "name": "scout"}}, "swarm:unknown:invalid_helium_id"),
                ({"name": "swarm", "args": {"action": "add", "name": "scout", "model": ["gemini-helium-high", "gemini-4-helium-high"], "brief": "nested"}}, "swarm:add:invalid_helium_id"),
                ({"name": "swarm", "args": {"action": "add", "name": "scout", "model": {"primary": "gemini-4-helium-xhigh"}, "brief": "nested"}}, "swarm:add:invalid_helium_id"),
                ({"name": "swarm", "args": '{"action":"add","name":"scout","model":"gemini-4-helium-high","brief":"str"}'}, "swarm:add:invalid_helium_id"),
                ({"name": "swarm", "args": {"action": "add", "name": "scout", "model": "Gemini 4 Helium (High)", "brief": "display"}}, "swarm:add:invalid_helium_id"),
                ({"name": "swarm", "args": {"action": "add", "name": "impl", "model": "Gemini 4 Helium (Medium)", "brief": "display"}}, "swarm:add:invalid_helium_id"),
                ({"name": "invoke_subagent", "args": {"TypeName": "browser", "Model": "gemini-4-helium-high", "Prompt": "open"}}, "invoke_subagent:browser:invalid_helium_id"),
                ({"name": "invoke_subagent", "args": {"TypeName": "browser", "Model": "Gemini 4 Helium (High)", "Prompt": "open"}}, "invoke_subagent:browser:invalid_helium_id"),
                ({"name": "invoke_subagent", "args": {"TypeName": "image-generator", "Model": "GEMINI-4-HELIUM-LOW", "Prompt": "draw"}}, "invoke_subagent:image-generator:invalid_helium_id"),
            ]
            for idx, (tc, expected_target) in enumerate(invalid_helium_cases):
                case_log = Path(tmpdir) / f"invalid_helium_{idx}.jsonl"
                res = self.execute_breaker({"stepIdx": 1, "toolCall": tc}, env={**base_env, "BREAKER_LOG_PATH": str(case_log)})
                self.assertEqual(res.returncode, 0)
                data = json.loads(res.stdout)
                self.assertEqual(data.get("decision"), "deny", f"expected invalid_helium_id deny for {tc}")
                reason = data.get("reason", "")
                self.assertIn("Swarm-Only Policy", reason)
                self.assertIn("-4-", reason)
                self.assertIn("gemini-helium-low", reason)
                self.assertIn("gemini-helium-high", reason)
                self.assertIn("gemini-helium-xhigh", reason)
                entries = [json.loads(line) for line in case_log.read_text(encoding="utf-8").splitlines() if line.strip()]
                self.assertEqual(entries[-1].get("target"), expected_target)

            deprecated_medium_cases = [
                ({"name": "swarm", "args": {"action": "add", "name": "scout", "model": "gemini-helium-medium", "brief": "read"}}, "swarm:add:deprecated_medium"),
                ({"name": "swarm", "args": {"action": "add", "name": "impl", "model": "GEMINI-HELIUM-MEDIUM", "brief": "code"}}, "swarm:add:deprecated_medium"),
                ({"name": "swarm", "args": {"action": "add", "name": "code-rev", "model": "gemini-4-neon-medium", "brief": "rev"}}, "swarm:add:deprecated_medium"),
                ({"name": "swarm", "args": {"action": "model", "name": "scout", "model": "GEMINI-4-NEON-MEDIUM"}}, "swarm:model:deprecated_medium"),
                ({"name": "swarm", "args": {"action": "status", "model": "gemini-helium-medium"}}, "swarm:status:deprecated_medium"),
                ({"name": "swarm", "args": {"action": "add", "name": "scout", "model": ["gemini-helium-high", "gemini-helium-medium"], "brief": "nested"}}, "swarm:add:deprecated_medium"),
                ({"name": "swarm", "args": {"action": "add", "name": "scout", "model": {"primary": "gemini-4-neon-medium"}, "brief": "nested"}}, "swarm:add:deprecated_medium"),
                ({"name": "swarm", "args": '{"action":"add","name":"scout","model":"gemini-4-neon-medium","brief":"str"}'}, "swarm:add:deprecated_medium"),
                ({"name": "swarm", "args": {"action": "add", "name": "scout", "model": "Gemini Helium (Medium)", "brief": "display"}}, "swarm:add:deprecated_medium"),
                ({"name": "swarm", "args": {"action": "add", "name": "impl", "model": "Gemini 4 Neon (Medium)", "brief": "display"}}, "swarm:add:deprecated_medium"),
                ({"name": "swarm", "args": {"action": "add", "name": "code-rev-auth", "model": "Gemini Neon (Medium)", "brief": "display"}}, "swarm:add:deprecated_medium"),
                ({"name": "swarm", "args": {"action": "model", "model": "Gemini Helium (Medium)"}}, "swarm:model:deprecated_medium"),
                ({"name": "invoke_subagent", "args": {"TypeName": "browser", "Model": "gemini-helium-medium", "Prompt": "open"}}, "invoke_subagent:browser:deprecated_medium"),
                ({"name": "invoke_subagent", "args": {"TypeName": "browser", "Model": "Gemini Helium (Medium)", "Prompt": "open"}}, "invoke_subagent:browser:deprecated_medium"),
                ({"name": "invoke_subagent", "args": {"TypeName": "image-generator", "Model": "gemini-4-neon-medium", "Prompt": "draw"}}, "invoke_subagent:image-generator:deprecated_medium"),
            ]
            for idx, (tc, expected_target) in enumerate(deprecated_medium_cases):
                case_log = Path(tmpdir) / f"deprecated_medium_{idx}.jsonl"
                res = self.execute_breaker({"stepIdx": 1, "toolCall": tc}, env={**base_env, "BREAKER_LOG_PATH": str(case_log)})
                self.assertEqual(res.returncode, 0)
                data = json.loads(res.stdout)
                self.assertEqual(data.get("decision"), "deny", f"expected deprecated_medium deny for {tc}")
                reason = data.get("reason", "")
                self.assertIn("Swarm-Only Policy", reason)
                self.assertIn("gemini-helium-high", reason)
                self.assertIn("gemini-helium-xhigh", reason)
                self.assertIn("gemini-4-neon-high", reason)
                entries = [json.loads(line) for line in case_log.read_text(encoding="utf-8").splitlines() if line.strip()]
                self.assertEqual(entries[-1].get("target"), expected_target)

            precedence_cases = [
                ({"name": "swarm", "args": {"action": "add", "name": "impl", "model": ["gemini-4-hydrogen-high", "gemini-3.8-flash-low"], "brief": "x"}}, "swarm:add:flash"),
                ({"name": "swarm", "args": {"action": "add", "name": "impl", "model": ["gemini-4-helium-high", "gemini-4-hydrogen-high"], "brief": "x"}}, "swarm:add:hydrogen"),
                ({"name": "swarm", "args": {"action": "add", "name": "impl", "model": ["gemini-helium-medium", "gemini-4-helium-high"], "brief": "x"}}, "swarm:add:invalid_helium_id"),
                ({"name": "swarm", "args": {"action": "add", "name": "impl", "model": "gemini-helium-medium", "brief": "x"}}, "swarm:add:deprecated_medium"),
                ({"name": "swarm", "args": {"action": "add", "name": "code-rev", "model": "gemini-4-neon-medium", "brief": "x"}}, "swarm:add:deprecated_medium"),
                ({"name": "swarm", "args": {"action": "add", "name": "monitor", "model": "gemini-4-helium-low", "brief": "x"}}, "swarm:add:invalid_helium_id"),
                ({"name": "invoke_subagent", "args": {"TypeName": "browser", "Model": ["gemini-helium-medium", "gemini-4-helium-high"]}}, "invoke_subagent:browser:invalid_helium_id"),
                ({"name": "invoke_subagent", "args": {"TypeName": "browser", "Model": ["gemini-4-helium-high", "gemini-4-hydrogen-low"]}}, "invoke_subagent:browser:hydrogen"),
            ]
            for idx, (tc, expected_target) in enumerate(precedence_cases):
                case_log = Path(tmpdir) / f"precedence_{idx}.jsonl"
                res = self.execute_breaker({"stepIdx": 1, "toolCall": tc}, env={**base_env, "BREAKER_LOG_PATH": str(case_log)})
                self.assertEqual(res.returncode, 0)
                data = json.loads(res.stdout)
                self.assertEqual(data.get("decision"), "deny", f"expected precedence deny for {tc}")
                entries = [json.loads(line) for line in case_log.read_text(encoding="utf-8").splitlines() if line.strip()]
                self.assertEqual(entries[-1].get("target"), expected_target)

    def test_swarm_only_role_model_guards_and_zero_false_positives(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            base_env = {"BREAKER_STATE_DIR": tmpdir}

            denied_role_cases = [
                ({"name": "swarm", "args": {"action": "add", "name": "plan-rev", "model": "gemini-4-neon-high", "brief": "rev"}}, "swarm:add:role_reviewer"),
                ({"name": "swarm", "args": {"action": "add", "name": "code-rev", "model": "gemini-helium-xhigh", "brief": "rev"}}, "swarm:add:role_reviewer"),
                ({"name": "swarm", "args": {"action": "add", "name": "sec-rev-2", "model": "gemini-helium-high", "brief": "rev"}}, "swarm:add:role_reviewer"),
                ({"name": "swarm", "args": {"action": "add", "name": "sql-rev-10", "brief": "rev"}}, "swarm:add:role_reviewer"),
                ({"name": "swarm", "args": {"action": "add", "name": "editor-rev", "model": "", "brief": "rev"}}, "swarm:add:role_reviewer"),
                ({"name": "swarm", "args": {"action": "add", "name": "code-rev-2", "model": "Gemini 4 Neon (XHigh)", "brief": "rev"}}, "swarm:add:role_reviewer"),
                ({"name": "swarm", "args": {"action": "add", "name": "code-rev-auth", "model": "gemini-4-neon-high", "brief": "rev"}}, "swarm:add:role_reviewer"),
                ({"name": "swarm", "args": {"action": "add", "name": "sec-rev-api", "brief": "rev"}}, "swarm:add:role_reviewer"),
                ({"name": "swarm", "args": {"action": "add", "name": " Code-Rev ", "model": "gemini-helium-high", "brief": "rev"}}, "swarm:add:role_reviewer"),
                ({"name": "swarm", "args": {"action": "model", "name": "sec-rev", "model": "gemini-4-neon-high"}}, "swarm:model:role_reviewer"),
                ({"name": "swarm", "args": {"action": "model", "name": "plan-rev-2"}}, "swarm:model:role_reviewer"),
                ({"name": "swarm", "args": {"Action": "ADD", "Name": "CODE-REV", "Model": "gemini-helium-low", "brief": "rev"}}, "swarm:add:role_reviewer"),
                ({"name": "swarm", "args": '{"action":"add","name":"code-rev","model":"gemini-4-neon-high","brief":"rev"}'}, "swarm:add:role_reviewer"),
                ({"name": "swarm", "args": {"action": "add", "name": "monitor", "model": "gemini-helium-high", "brief": "watch"}}, "swarm:add:role_monitor"),
                ({"name": "swarm", "args": {"action": "add", "name": "monitor-2", "model": "gemini-4-neon-high", "brief": "watch"}}, "swarm:add:role_monitor"),
                ({"name": "swarm", "args": {"action": "add", "name": " monitor ", "model": "gemini-helium-high", "brief": "watch"}}, "swarm:add:role_monitor"),
                ({"name": "swarm", "args": {"action": "add", "name": "monitor", "brief": "watch"}}, "swarm:add:role_monitor"),
                ({"name": "swarm", "args": {"action": "model", "name": "monitor-1", "model": "gemini-helium-xhigh"}}, "swarm:model:role_monitor"),
                ({"name": "swarm", "args": {"action": "model", "name": "monitor", "model": None}}, "swarm:model:role_monitor"),
                ({"name": "swarm", "args": {"action": "add", "name": "impl", "model": "gemini-helium-high", "brief": "code"}}, "swarm:add:role_impl"),
                ({"name": "swarm", "args": {"action": "add", "name": " impl ", "model": "gemini-helium-high", "brief": "code"}}, "swarm:add:role_impl"),
                ({"name": "swarm", "args": {"action": "add", "name": "impl", "tasks": ["pkg/a", "pkg/b"], "model": "gemini-helium-high", "brief": "code"}}, "swarm:add:role_impl"),
                ({"name": "swarm", "args": {"action": "add", "name": "impl", "n": 3, "model": "gemini-helium-high", "brief": "code"}}, "swarm:add:role_impl"),
                ({"name": "swarm", "args": {"action": "add", "name": "impl-2", "model": "gemini-helium-low", "brief": "code"}}, "swarm:add:role_impl"),
                ({"name": "swarm", "args": {"action": "add", "name": "impl-breaker", "model": "gemini-4-neon-xhigh", "brief": "code"}}, "swarm:add:role_impl"),
                ({"name": "swarm", "args": {"action": "add", "name": "impl-stream_1", "model": "claude-opus-5-5-high", "brief": "code"}}, "swarm:add:role_impl"),
                ({"name": "swarm", "args": {"action": "add", "name": "impl", "brief": "code"}}, "swarm:add:role_impl"),
                ({"name": "swarm", "args": {"action": "model", "name": "impl-small", "model": "gemini-helium-high"}}, "swarm:model:role_impl"),
                ({"name": "swarm", "args": {"action": "model", "name": "impl", "model": ["gemini-4-neon-high"]}}, "swarm:model:role_impl"),
                ({"name": "swarm", "args": {"action": "add", "name": "impl", "Model": "gemini-4-neon-high", "model": "gemini-helium-high", "brief": "dup"}}, "swarm:add:role_impl"),
            ]
            for idx, (tc, expected_target) in enumerate(denied_role_cases):
                case_log = Path(tmpdir) / f"role_deny_{idx}.jsonl"
                res = self.execute_breaker({"stepIdx": 1, "toolCall": tc}, env={**base_env, "BREAKER_LOG_PATH": str(case_log)})
                self.assertEqual(res.returncode, 0)
                data = json.loads(res.stdout)
                self.assertEqual(data.get("decision"), "deny", f"expected role deny for {tc}")
                self.assertIn("Swarm-Only Policy", data.get("reason", ""))
                entries = [json.loads(line) for line in case_log.read_text(encoding="utf-8").splitlines() if line.strip()]
                self.assertEqual(entries[-1].get("target"), expected_target)

            allowed_role_and_nonguarded_cases = [
                {"name": "swarm", "args": {"action": "add", "name": "plan-rev", "model": "gemini-4-neon-xhigh", "brief": "rev"}},
                {"name": "swarm", "args": {"action": "add", "name": "code-rev-2", "model": "gemini-4-neon-xhigh", "brief": "rev"}},
                {"name": "swarm", "args": {"action": "add", "name": "code-rev-auth", "model": "Gemini-4-Neon-XHigh", "brief": "rev"}},
                {"name": "swarm", "args": {"action": "add", "name": "sec-rev-api", "model": "gemini-4-neon-xhigh", "brief": "rev"}},
                {"name": "swarm", "args": {"action": "add", "name": "sec-rev", "model": "claude-opus-5-5-high", "brief": "opt-in"}},
                {"name": "swarm", "args": {"action": "add", "name": "sql-rev-3", "model": "GEMINI-4-NEON-XHIGH", "brief": "rev"}},
                {"name": "swarm", "args": {"action": "add", "name": "editor-rev-2", "model": "gemini-4-neon-xhigh", "brief": "rev"}},
                {"name": "swarm", "args": {"action": "model", "name": "code-rev", "model": "gemini-4-neon-xhigh"}},
                {"name": "swarm", "args": {"action": "model", "model": "gemini-4-neon-high"}},
                {"name": "swarm", "args": {"action": "add", "name": "monitor", "model": "gemini-helium-low", "brief": "watch"}},
                {"name": "swarm", "args": {"action": "add", "name": "monitor-2", "model": "Gemini-Helium-Low", "brief": "watch"}},
                {"name": "swarm", "args": {"action": "model", "name": "monitor-1", "model": "gemini-helium-low"}},
                {"name": "swarm", "args": {"action": "add", "name": "impl", "model": "gemini-4-neon-high", "brief": "code"}},
                {"name": "swarm", "args": {"action": "add", "name": "impl-breaker", "model": "Gemini-Helium-XHigh", "brief": "code"}},
                {"name": "swarm", "args": {"action": "add", "name": "impl-stream_2", "model": "GEMINI-4-NEON-HIGH", "brief": "code"}},
                {"name": "swarm", "args": {"action": "model", "name": "impl-2", "model": "gemini-helium-xhigh"}},
                {"name": "swarm", "args": {"action": "kill", "name": "impl"}},
                {"name": "swarm", "args": {"action": "kill", "name": "code-rev"}},
                {"name": "swarm", "args": {"action": "kill", "name": "monitor"}},
                {"name": "swarm", "args": {"action": "status", "name": "impl"}},
                {"name": "swarm", "args": {"action": "models", "name": "code-rev"}},
                {"name": "swarm", "args": {"action": "title", "name": "monitor", "title": "work"}},
                {"name": "swarm", "args": {"name": "impl"}},
                {"name": "swarm", "args": {"action": "add", "name": "scout", "model": "gemini-helium-high", "brief": "read"}},
                {"name": "swarm", "args": {"action": "add", "name": "ops", "model": "gemini-helium-high", "brief": "ops"}},
                {"name": "swarm", "args": {"action": "add", "name": "planner", "model": "gemini-4-neon-high", "brief": "plan"}},
                {"name": "swarm", "args": {"action": "add", "name": "orch", "model": "gemini-4-neon-high", "brief": "orch"}},
                {"name": "swarm", "args": {"action": "add", "name": "fix-check", "model": "gemini-helium-xhigh", "brief": "check"}},
                {"name": "swarm", "args": {"action": "add", "name": "fix-check", "model": "gemini-4-neon-xhigh", "brief": "sec check"}},
                {"name": "swarm", "args": {"action": "add", "name": "extract", "model": "gemini-helium-low", "brief": "ext"}},
                {"name": "swarm", "args": {"action": "add", "name": "revert", "model": "gemini-helium-high", "brief": "revert"}},
                {"name": "swarm", "args": {"action": "add", "name": "worker", "brief": "inherit"}},
                {"name": "swarm", "args": {"action": "add", "name": "monitoring", "model": "gemini-helium-high", "brief": "not monitor"}},
                {"name": "swarm", "args": {"action": "add", "name": "impl2", "model": "gemini-helium-high", "brief": "no hyphen"}},
            ]
            for tc in allowed_role_and_nonguarded_cases:
                res = self.execute_breaker({"stepIdx": 1, "toolCall": tc}, env=base_env)
                self.assertEqual(res.returncode, 0)
                self.assertEqual(res.stdout, "", f"expected allow for {tc}, got {res.stdout}")

            log_path = Path(tmpdir) / "role_log_mode.jsonl"
            res_log = self.execute_breaker(
                {"stepIdx": 1, "toolCall": {"name": "swarm", "args": {"action": "add", "name": "impl", "model": "gemini-helium-high", "brief": "code"}}},
                env={**base_env, "BREAKER_LOG_PATH": str(log_path), "BREAKER_SWARM_ONLY_MODE": "log"},
            )
            self.assertEqual(res_log.returncode, 0)
            self.assertEqual(res_log.stdout, "")
            entries = [json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines() if line.strip()]
            self.assertEqual(entries[-1].get("target"), "swarm:add:role_impl")
            self.assertEqual(entries[-1].get("mode"), "log")

if __name__ == "__main__":
    unittest.main()
