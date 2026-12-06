from django.db import migrations

SQL = """
ALTER TABLE identity_trustedportalinstallation OWNER TO chatballs_schema;
ALTER TABLE identity_operatorprovisionrequest OWNER TO chatballs_schema;
REVOKE ALL ON identity_trustedportalinstallation, identity_operatorprovisionrequest
    FROM PUBLIC, chatballs_runtime_app, chatballs_runtime_platform;
GRANT SELECT ON identity_trustedportalinstallation TO chatballs_runtime_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON identity_operatorprovisionrequest TO chatballs_runtime_app;
GRANT INSERT (provision_installation_id, provision_company) ON identity_operatoroauthclient TO chatballs_runtime_app;
"""
REVERSE = """
REVOKE INSERT (provision_installation_id, provision_company) ON identity_operatoroauthclient FROM chatballs_runtime_app;
REVOKE ALL ON identity_trustedportalinstallation, identity_operatorprovisionrequest FROM chatballs_runtime_app;
"""


class Migration(migrations.Migration):
    dependencies = [
        ("tenancy", "0097_operator_oauth_client_management"),
        ("identity", "0058_operator_provisioning"),
    ]
    operations = [migrations.RunSQL(SQL, REVERSE)]
