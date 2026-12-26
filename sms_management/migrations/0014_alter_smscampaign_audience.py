from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('sms_management', '0013_alter_smsrecipient_status'),
    ]

    operations = [
        migrations.AlterField(
            model_name='smscampaign',
            name='audience',
            field=models.CharField(
                choices=[
                    ('all_guardians', 'সকল অভিভাবক'),
                    ('class_guardians', 'নির্বাচিত শ্রেণির অভিভাবক'),
                    ('selected_guardians', 'নির্বাচিত শিক্ষার্থীর অভিভাবক'),
                    ('old_students_all', 'সকল পুরাতন শিক্ষার্থীর অভিভাবক'),
                    ('old_students_year', 'নির্দিষ্ট সনের পুরাতন শিক্ষার্থীর অভিভাবক'),
                    ('all_teachers', 'সকল শিক্ষক'),
                    ('selected_teachers', 'নির্বাচিত শিক্ষক'),
                    ('all_office_staff', 'সকল অফিস স্টাফ'),
                    ('selected_office_staff', 'নির্বাচিত অফিস স্টাফ'),
                    ('everyone', 'সকলকে SMS পাঠান (Everyone)'),
                    ('test', 'একটি নম্বরে পরীক্ষামূলক SMS'),
                ],
                max_length=32,
            ),
        ),
    ]
