from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("conversations", "0060_merge_upstream_1312")]

    operations = [
        migrations.AddField(
            model_name="connectionidentity",
            name="owner_shared_phone",
            field=models.CharField(blank=True, db_default="", default="", max_length=16),
        ),
    ]
