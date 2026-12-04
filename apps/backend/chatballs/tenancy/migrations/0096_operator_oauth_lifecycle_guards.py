from django.db import migrations

SQL = """
ALTER TABLE identity_operatoroauthrefresh OWNER TO chatballs_schema;
ALTER TABLE identity_operatoroauthrefresh ENABLE ROW LEVEL SECURITY;
ALTER TABLE identity_operatoroauthrefresh FORCE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE identity_operatoroauthrefresh FROM PUBLIC, chatballs_runtime_app, chatballs_runtime_platform;
GRANT ALL ON TABLE identity_operatoroauthrefresh TO chatballs_schema;
GRANT SELECT, INSERT, UPDATE (used_at) ON TABLE identity_operatoroauthrefresh TO chatballs_runtime_app;
GRANT USAGE ON SEQUENCE identity_operatoroauthrefresh_id_seq TO chatballs_runtime_app;
CREATE POLICY chatballs_tenant_isolation ON identity_operatoroauthrefresh
    FOR ALL TO chatballs_runtime_app
    USING (organization_id = chatballs.current_organization_id())
    WITH CHECK (organization_id = chatballs.current_organization_id());
CREATE POLICY chatballs_schema_access ON identity_operatoroauthrefresh
    FOR ALL TO chatballs_schema USING (true) WITH CHECK (true);
CREATE CONSTRAINT TRIGGER operator_oauth_refresh_family_tenant
AFTER INSERT OR UPDATE ON identity_operatoroauthrefresh
DEFERRABLE INITIALLY IMMEDIATE FOR EACH ROW EXECUTE FUNCTION
chatballs.enforce_tenant_fk('identity_operatoroauthgrant', 'grant_id');
GRANT UPDATE (authorized_at, authorization_expires_at, idle_expires_at, rotations)
    ON identity_operatoroauthgrant TO chatballs_runtime_app;
"""

REVERSE_SQL = """
REVOKE UPDATE (authorized_at, authorization_expires_at, idle_expires_at, rotations)
    ON identity_operatoroauthgrant FROM chatballs_runtime_app;
DROP TRIGGER operator_oauth_refresh_family_tenant ON identity_operatoroauthrefresh;
DROP POLICY chatballs_tenant_isolation ON identity_operatoroauthrefresh;
DROP POLICY chatballs_schema_access ON identity_operatoroauthrefresh;
ALTER TABLE identity_operatoroauthrefresh NO FORCE ROW LEVEL SECURITY;
ALTER TABLE identity_operatoroauthrefresh DISABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE identity_operatoroauthrefresh FROM chatballs_runtime_app;
REVOKE USAGE ON SEQUENCE identity_operatoroauthrefresh_id_seq FROM chatballs_runtime_app;
"""


class Migration(migrations.Migration):
    dependencies = [("tenancy", "0095_operator_oauth_guards"), ("identity", "0057_operator_oauth_lifecycle")]
    operations = [migrations.RunSQL(SQL, REVERSE_SQL)]
