from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("identity", "0059_operator_durable_grants")]
    operations = [
        migrations.AddField(
            model_name="operatoroauthgrant", name="refresh_operation",
            field=models.CharField(max_length=64, blank=True, default=""),
        ),
        migrations.AddField(
            model_name="operatoroauthgrant", name="refresh_recovery_until",
            field=models.DateTimeField(null=True),
        ),
        migrations.AddField(
            model_name="humanuser", name="operator_oauth_epoch",
            field=models.PositiveBigIntegerField(default=0, db_default=0),
        ),
        migrations.AddField(
            model_name="organizationmembership", name="operator_oauth_epoch",
            field=models.PositiveBigIntegerField(default=0, db_default=0),
        ),
    ]
