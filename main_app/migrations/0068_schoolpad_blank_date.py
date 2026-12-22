from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('main_app', '0067_schoolpad_headmaster_signature'),
    ]

    operations = [
        migrations.AlterField(
            model_name='schoolpad',
            name='pad_date',
            field=models.DateField(blank=True, default=None, null=True, verbose_name='তারিখ'),
        ),
    ]
