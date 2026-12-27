"""Regression checks for credentials and action references in checked-in workflows."""
from pathlib import Path
import unittest

import yaml


class WorkflowPolicy(unittest.TestCase):
    def test_actions_and_checkout(self):
        root = Path(__file__).resolve().parents[1]
        paths = list((root / ".github/workflows").glob("*.y*ml"))
        self.assertTrue(paths)
        for path in paths:
            doc = yaml.load(path.read_text(encoding="utf-8"), Loader=yaml.BaseLoader)
            self.assertNotIn("pull_request_target", doc["on"], path)
            for name, job in doc["jobs"].items():
                with self.subTest(workflow=path.name, job=name):
                    for step in [job, *job.get("steps", [])]:
                        action = step.get("uses", "")
                        if not action or action.startswith("./"):
                            continue
                        self.assertRegex(action, r"@[0-9a-f]{40}$")
                        if action.startswith("actions/checkout@"):
                            self.assertEqual(step.get("with", {}).get("persist-credentials"), "false")
