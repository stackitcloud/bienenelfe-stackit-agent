"""Recovery policy must respect disabled services, startup and maintenance."""

import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location(
    "supervise", Path(__file__).resolve().parents[2] / "scripts/supervise.py"
)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


def container(running=True, health="healthy", restarting=False):
    return {"State": {"Running": running, "Restarting": restarting, "Health": {"Status": health}}}


class SupervisionTests(unittest.TestCase):
    def test_media_paths_resolve_relative_to_its_compose_directory(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(module, "run") as run:
            module.supervise("media", "start", Path(directory))
            command = run.call_args.args[0]
            self.assertEqual(
                command[command.index("--project-directory") + 1],
                str(Path(directory) / "deploy/media"),
            )
            self.assertEqual(
                command[command.index("--env-file") + 1], str(Path(directory) / ".env")
            )

    def test_disabled_local_media_is_never_started(self):
        self.assertFalse(module.needs_recovery([], 0))
        self.assertFalse(module.needs_recovery([container(False, "unhealthy")], 0))

    def test_starting_and_docker_restart_are_not_interrupted(self):
        self.assertFalse(module.needs_recovery([container(health="starting")], 1))
        self.assertFalse(module.needs_recovery([container(False, restarting=True)], 1))

    def test_missing_stopped_and_unhealthy_services_are_detected(self):
        for containers in ([], [container(False)], [container(health="unhealthy")]):
            self.assertTrue(module.needs_recovery(containers, 1))

    def test_repeated_failure_and_cooldown(self):
        record = {}
        unhealthy = [container(health="unhealthy")]
        self.assertFalse(module.recovery_due(unhealthy, 1, record, 1000))
        self.assertTrue(module.recovery_due(unhealthy, 1, record, 1060))
        record.update(attempted=1060, failures=0)
        self.assertFalse(module.recovery_due(unhealthy, 1, record, 1120))
        self.assertFalse(module.recovery_due(unhealthy, 1, record, 1180))
        self.assertTrue(module.recovery_due(unhealthy, 1, record, 1660))
        self.assertFalse(module.recovery_due([container()], 1, record, 1720))
        self.assertEqual(record["failures"], 0)

    def test_maintenance_prevents_start_and_recovery(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(module, "run") as run:
            root = Path(directory)
            (root / ".local").mkdir()
            (root / ".local/maintenance").touch()
            for action in ("start", "check"):
                module.supervise("media", action, root)
            run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
