from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [("tenancy", "0096_operator_oauth_lifecycle_guards")]
    operations = [migrations.RunSQL(
        """
        GRANT INSERT, UPDATE (label, secret_hash, redirect_uris, scopes, revision, enabled)
            ON identity_operatoroauthclient TO chatballs_runtime_app;
        GRANT USAGE ON SEQUENCE identity_operatoroauthclient_id_seq TO chatballs_runtime_app;
        """,
        """
        REVOKE INSERT, UPDATE (label, secret_hash, redirect_uris, scopes, revision, enabled)
            ON identity_operatoroauthclient FROM chatballs_runtime_app;
        REVOKE USAGE ON SEQUENCE identity_operatoroauthclient_id_seq FROM chatballs_runtime_app;
        """,
    )]
