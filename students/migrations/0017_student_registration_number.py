from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('students', '0016_student_id_optional'),
    ]

    operations = [
        migrations.AddField(
            model_name='student',
            name='registration_number',
            field=models.CharField(blank=True, max_length=50, verbose_name='Registration Number'),
        ),
    ]
