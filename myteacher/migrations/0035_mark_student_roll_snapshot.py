from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('myteacher', '0034_testimonial_tense_choices'),
    ]

    operations = [
        migrations.AddField(
            model_name='mark',
            name='student_roll_snapshot',
            field=models.PositiveIntegerField(
                blank=True,
                null=True,
                verbose_name='Student Class Roll at Mark Entry',
            ),
        ),
    ]
