from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('myteacher', '0027_classteacheraccess'),
    ]

    operations = [
        migrations.AddField(
            model_name='teacher',
            name='can_use_manual_asr',
            field=models.BooleanField(default=True, verbose_name='Manual ASR'),
        ),
    ]
