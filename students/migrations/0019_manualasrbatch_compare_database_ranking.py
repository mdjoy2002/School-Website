from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('students', '0018_alter_student_group'),
    ]

    operations = [
        migrations.AddField(
            model_name='manualasrbatch',
            name='compare_database_ranking',
            field=models.BooleanField(
                default=False,
                verbose_name='Compare with database students for position',
            ),
        ),
    ]
