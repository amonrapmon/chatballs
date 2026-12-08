from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [("tenancy", "0098_operator_provision_guards"), ("identity", "0059_operator_durable_grants")]
    operations = [migrations.RunSQL(
        "GRANT UPDATE (session_reference) ON identity_operatoroauthgrant TO chatballs_runtime_app;",
        "REVOKE UPDATE (session_reference) ON identity_operatoroauthgrant FROM chatballs_runtime_app;",
    )]
