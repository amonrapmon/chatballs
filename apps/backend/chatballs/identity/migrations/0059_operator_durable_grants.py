from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("identity", "0058_operator_provisioning")]
    operations = [
        migrations.AddField(
            model_name="operatoroauthgrant", name="security_stamp",
            field=models.CharField(max_length=64, blank=True, default=""),
        ),
        migrations.AlterField(
            model_name="operatoroauthgrant", name="rotations",
            field=models.PositiveBigIntegerField(default=0),
        ),
    ]
