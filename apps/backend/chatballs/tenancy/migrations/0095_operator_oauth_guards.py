from django.db import migrations

TABLES = ("identity_operatoroauthclient", "identity_operatoroauthgrant")

FORWARD_SQL = "\n".join(f"""
ALTER TABLE {table} OWNER TO chatballs_schema;
ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;
ALTER TABLE {table} FORCE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE {table} FROM PUBLIC, chatballs_runtime_app, chatballs_runtime_platform;
GRANT ALL ON TABLE {table} TO chatballs_schema;
GRANT SELECT ON TABLE {table} TO chatballs_runtime_app;
GRANT ALL ON SEQUENCE {table}_id_seq TO chatballs_schema;
CREATE POLICY chatballs_tenant_isolation ON {table}
    FOR ALL TO chatballs_runtime_app
    USING (organization_id = chatballs.current_organization_id())
    WITH CHECK (organization_id = chatballs.current_organization_id());
CREATE POLICY chatballs_schema_access ON {table}
    FOR ALL TO chatballs_schema USING (true) WITH CHECK (true);
""" for table in TABLES) + """
GRANT INSERT, UPDATE (token_digest, token_expires_at, revoked) ON TABLE identity_operatoroauthgrant TO chatballs_runtime_app;
GRANT USAGE ON SEQUENCE identity_operatoroauthgrant_id_seq TO chatballs_runtime_app;
CREATE CONSTRAINT TRIGGER operator_oauth_client_tenant
AFTER INSERT OR UPDATE ON identity_operatoroauthgrant
DEFERRABLE INITIALLY IMMEDIATE FOR EACH ROW EXECUTE FUNCTION
chatballs.enforce_tenant_fk('identity_operatoroauthclient', 'client_id');
CREATE CONSTRAINT TRIGGER operator_oauth_membership_tenant
AFTER INSERT OR UPDATE ON identity_operatoroauthgrant
DEFERRABLE INITIALLY IMMEDIATE FOR EACH ROW EXECUTE FUNCTION
chatballs.enforce_tenant_fk('identity_employeeprofile', 'membership_id');
"""

REVERSE_SQL = """
DROP TRIGGER operator_oauth_client_tenant ON identity_operatoroauthgrant;
DROP TRIGGER operator_oauth_membership_tenant ON identity_operatoroauthgrant;
REVOKE INSERT, UPDATE (token_digest, token_expires_at, revoked) ON TABLE identity_operatoroauthgrant FROM chatballs_runtime_app;
REVOKE USAGE ON SEQUENCE identity_operatoroauthgrant_id_seq FROM chatballs_runtime_app;
""" + "\n".join(f"""
DROP POLICY chatballs_tenant_isolation ON {table};
DROP POLICY chatballs_schema_access ON {table};
ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY;
ALTER TABLE {table} DISABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE {table} FROM chatballs_runtime_app;
""" for table in reversed(TABLES))


class Migration(migrations.Migration):
    dependencies = [("tenancy", "0094_merge_upstream_1312"), ("identity", "0056_operator_oauth")]

    operations = [migrations.RunSQL(FORWARD_SQL, REVERSE_SQL)]
