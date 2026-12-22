from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('main_app', '0065_schoolpad'),
    ]

    operations = [
        migrations.AddField(
            model_name='schoolpad',
            name='headmaster_name',
            field=models.CharField(
                blank=True,
                default='মোঃ সেলিম সরদার',
                max_length=150,
                verbose_name='প্রধান শিক্ষকের নাম',
            ),
        ),
        migrations.AddField(
            model_name='schoolpad',
            name='headmaster_signature',
            field=models.ImageField(
                blank=True,
                upload_to='school_pad_signatures/',
                verbose_name='প্রধান শিক্ষকের স্বাক্ষর',
            ),
        ),
    ]
