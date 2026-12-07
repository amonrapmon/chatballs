from django.db import migrations

SQL = """
GRANT UPDATE (refresh_operation, refresh_recovery_until)
    ON identity_operatoroauthgrant TO chatballs_runtime_app;
CREATE FUNCTION chatballs.operator_oauth_user_epoch() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    NEW.operator_oauth_epoch := OLD.operator_oauth_epoch
      + (ROW(NEW.is_active, NEW.password, NEW.must_change_password, NEW.totp_enabled, NEW.totp_secret)
         IS DISTINCT FROM ROW(OLD.is_active, OLD.password, OLD.must_change_password, OLD.totp_enabled, OLD.totp_secret))::integer;
    RETURN NEW;
END $$;
CREATE FUNCTION chatballs.operator_oauth_membership_epoch() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    NEW.operator_oauth_epoch := OLD.operator_oauth_epoch
      + (ROW(NEW.blocked_at, NEW.dismissed_at, NEW.totp_required)
         IS DISTINCT FROM ROW(OLD.blocked_at, OLD.dismissed_at, OLD.totp_required))::integer;
    RETURN NEW;
END $$;
CREATE TRIGGER operator_oauth_user_epoch BEFORE UPDATE ON identity_humanuser
  FOR EACH ROW EXECUTE FUNCTION chatballs.operator_oauth_user_epoch();
CREATE TRIGGER operator_oauth_membership_epoch BEFORE UPDATE ON identity_employeeprofile
  FOR EACH ROW EXECUTE FUNCTION chatballs.operator_oauth_membership_epoch();
"""
UNDO = """
DROP TRIGGER operator_oauth_membership_epoch ON identity_employeeprofile;
DROP TRIGGER operator_oauth_user_epoch ON identity_humanuser;
DROP FUNCTION chatballs.operator_oauth_membership_epoch();
DROP FUNCTION chatballs.operator_oauth_user_epoch();
REVOKE UPDATE (refresh_operation, refresh_recovery_until)
    ON identity_operatoroauthgrant FROM chatballs_runtime_app;
"""


class Migration(migrations.Migration):
    dependencies = [
        ("tenancy", "0099_operator_durable_grants"),
        ("identity", "0060_operator_refresh_recovery"),
    ]
    operations = [migrations.RunSQL(SQL, UNDO)]
