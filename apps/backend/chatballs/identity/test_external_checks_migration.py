from django.db import connection
from django.db.migrations.executor import MigrationExecutor

from chatballs.migration_testing import MigrationTestCase

FORK_122 = [("identity", "0049_external_execution_configuration"), ("updates", "0001_initial")]
UPSTREAM_124 = [("identity", "0051_membership_dismissal"), ("updates", "0007_announcement_retry")]


class ExternalChecksMigrationTests(MigrationTestCase):
    def assert_upgrade_preserves_choice(self, before, old_policy, expected):
        executor = MigrationExecutor(connection)
        executor.migrate(before)
        old_settings = executor.loader.project_state(before).apps.get_model("identity", "InstanceSettings")
        old_settings.objects.create(pk=1, public_host="existing.example.test", **old_policy)

        executor = MigrationExecutor(connection)
        latest = executor.loader.graph.leaf_nodes()
        executor.migrate(latest)
        new_settings = executor.loader.project_state(latest).apps.get_model("identity", "InstanceSettings")
        row = new_settings.objects.get(pk=1)
        self.assertEqual((row.external_checks_enabled, row.external_checks_revision), expected)
        self.assertEqual(row.public_host, "existing.example.test")

    def test_fork_122_defaults_off(self):
        self.assert_upgrade_preserves_choice(FORK_122, {}, (False, 0))

    def test_upstream_124_defaults_off(self):
        self.assert_upgrade_preserves_choice(UPSTREAM_124, {}, (False, 0))

    def test_explicit_opt_in_survives(self):
        self.assert_upgrade_preserves_choice(
            UPSTREAM_124, {"external_checks_enabled": True, "external_checks_revision": 2}, (True, 2),
        )

    def test_explicit_opt_out_survives(self):
        self.assert_upgrade_preserves_choice(
            UPSTREAM_124, {"external_checks_enabled": False, "external_checks_revision": 1}, (False, 1),
        )
