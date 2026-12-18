from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("accounts", "0001_initial"),
    ]

    operations = [
        migrations.AddField(
            model_name="membership",
            name="can_add_items",
            field=models.BooleanField(default=True, verbose_name="Can add products"),
        ),
        migrations.AddField(
            model_name="membership",
            name="can_edit_items",
            field=models.BooleanField(default=True, verbose_name="Can edit products"),
        ),
        migrations.AddField(
            model_name="membership",
            name="can_restock",
            field=models.BooleanField(default=True, verbose_name="Can record restocks"),
        ),
    ]
