from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('main_app', '0068_schoolpad_blank_date'),
    ]

    operations = [
        migrations.AddField(
            model_name='dailyvisitor',
            name='browser',
            field=models.CharField(
                choices=[
                    ('Chrome', 'Chrome'),
                    ('Firefox', 'Firefox'),
                    ('Edge', 'Edge'),
                    ('Safari', 'Safari'),
                    ('Opera', 'Opera'),
                    ('Other', 'Other'),
                ],
                default='Other',
                max_length=20,
                verbose_name='ব্রাউজার',
            ),
        ),
        migrations.AddField(
            model_name='dailyvisitor',
            name='browser_version',
            field=models.CharField(blank=True, max_length=40, verbose_name='ব্রাউজার ভার্সন'),
        ),
        migrations.AddField(
            model_name='dailyvisitor',
            name='city',
            field=models.CharField(blank=True, max_length=100, verbose_name='শহর'),
        ),
        migrations.AddField(
            model_name='dailyvisitor',
            name='country',
            field=models.CharField(blank=True, max_length=100, verbose_name='দেশ'),
        ),
        migrations.AddField(
            model_name='dailyvisitor',
            name='device_type',
            field=models.CharField(
                choices=[
                    ('desktop', 'Desktop'),
                    ('laptop', 'Laptop'),
                    ('mobile', 'Mobile'),
                    ('tablet', 'Tablet'),
                    ('unknown', 'Unknown'),
                ],
                default='unknown',
                max_length=10,
                verbose_name='ডিভাইস',
            ),
        ),
        migrations.AddField(
            model_name='dailyvisitor',
            name='isp',
            field=models.CharField(blank=True, max_length=150, verbose_name='আইএসপি'),
        ),
        migrations.AddField(
            model_name='dailyvisitor',
            name='operating_system',
            field=models.CharField(
                choices=[
                    ('Windows', 'Windows'),
                    ('Android', 'Android'),
                    ('iOS', 'iOS'),
                    ('macOS', 'macOS'),
                    ('Linux', 'Linux'),
                    ('Other', 'Other'),
                ],
                default='Other',
                max_length=20,
                verbose_name='অপারেটিং সিস্টেম',
            ),
        ),
        migrations.AddField(
            model_name='dailyvisitor',
            name='operating_system_version',
            field=models.CharField(blank=True, max_length=40, verbose_name='অপারেটিং সিস্টেম ভার্সন'),
        ),
        migrations.AddField(
            model_name='dailyvisitor',
            name='page_url',
            field=models.CharField(blank=True, max_length=500, verbose_name='পেজ'),
        ),
        migrations.AddField(
            model_name='dailyvisitor',
            name='region',
            field=models.CharField(blank=True, max_length=100, verbose_name='বিভাগ/রাজ্য'),
        ),
        migrations.AddIndex(
            model_name='dailyvisitor',
            index=models.Index(fields=['ip_address'], name='main_app_daily_ip_idx'),
        ),
    ]
