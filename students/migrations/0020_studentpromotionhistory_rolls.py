from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('students', '0019_manualasrbatch_compare_database_ranking'),
    ]

    operations = [
        migrations.AddField(
            model_name='studentpromotionhistory',
            name='from_roll',
            field=models.PositiveIntegerField(blank=True, null=True, verbose_name='From Class Roll'),
        ),
        migrations.AddField(
            model_name='studentpromotionhistory',
            name='to_roll',
            field=models.PositiveIntegerField(blank=True, null=True, verbose_name='To Class Roll'),
        ),
    ]
