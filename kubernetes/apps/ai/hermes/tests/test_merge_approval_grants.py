import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


MERGE_GRANTS = Path(__file__).resolve().parents[1] / "app" / "bootstrap" / "merge_approval_grants.py"
LOGS = "mcp:flux-operator/get_kubernetes_logs"
EVENTS = "mcp:flux-operator/get_kubernetes_events"
OPERATOR = "mcp:kubernetes/pods_exec"


class MergeApprovalGrantsTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.config = Path(directory.name) / "config.yaml"
        self.managed = Path(directory.name) / "config-managed.yaml"
        self.state = Path(directory.name) / "managed-grants.json"

    def merge(self, *managed_grants):
        self.managed.write_text(json.dumps({"command_allowlist": managed_grants}))
        subprocess.run(
            [sys.executable, "-B", str(MERGE_GRANTS), str(self.config), str(self.managed), str(self.state)],
            check=True,
            capture_output=True,
            text=True,
        )
        output = subprocess.check_output(["yq", "-o=json", ".", str(self.config)], text=True)
        return json.loads(output)

    def test_fresh_config_adds_grants_once(self):
        self.config.write_text("{}\n")
        self.config.chmod(0o640)
        result = self.merge(LOGS, EVENTS)
        self.assertCountEqual(result["command_allowlist"], [LOGS, EVENTS])
        self.assertEqual(self.merge(LOGS, EVENTS), result)
        self.assertEqual(self.config.stat().st_mode & 0o777, 0o640)

    def test_removed_managed_grant_leaves_operator_grants(self):
        self.config.write_text(json.dumps({
            "approvals": {"mode": "smart"},
            "command_allowlist": [OPERATOR, LOGS],
        }))
        result = self.merge(LOGS, EVENTS)
        self.assertCountEqual(result["command_allowlist"], [OPERATOR, LOGS, EVENTS])
        self.assertEqual(self.merge(LOGS, EVENTS), result)
        self.assertCountEqual(json.loads(self.state.read_text()), [EVENTS])

        result = self.merge()
        self.assertCountEqual(result["command_allowlist"], [OPERATOR, LOGS])
        self.assertEqual(result["approvals"], {"mode": "smart"})
        self.assertEqual(self.merge(), result)

    def test_legacy_yaml_list_keeps_operator_grants(self):
        self.config.write_text(f"""command_allowlist: '[{OPERATOR}, "on", "012"]'\n""")
        result = self.merge(LOGS)
        self.assertCountEqual(result["command_allowlist"], [OPERATOR, "on", "012", LOGS])
        self.assertEqual(self.merge(LOGS), result)

    def test_malformed_legacy_grants_do_not_block_startup(self):
        for grants in ("[", "[1]", "[on]", "false", None):
            with self.subTest(grants=grants):
                self.config.write_text(json.dumps({"command_allowlist": grants}))
                self.assertEqual(self.merge(LOGS)["command_allowlist"], [LOGS])

    def test_interrupted_config_update_can_revoke_either_grant(self):
        for active_grant in (LOGS, EVENTS):
            with self.subTest(active_grant=active_grant):
                self.state.write_text(json.dumps([LOGS, EVENTS]))
                self.config.write_text(json.dumps({"command_allowlist": [OPERATOR, active_grant]}))
                self.assertEqual(self.merge()["command_allowlist"], [OPERATOR])
