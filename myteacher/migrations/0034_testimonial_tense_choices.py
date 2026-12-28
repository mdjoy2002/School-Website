from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('myteacher', '0033_alter_staffaccount_user'),
    ]

    operations = [
        migrations.AlterField(
            model_name='testimonial',
            name='status',
            field=models.CharField(
                choices=[
                    ('current', 'Current Student'),
                    ('current_present', 'Current Student - Present Tense'),
                    ('current_past', 'Current Student - Past Tense'),
                    ('ssc_passed', 'SSC Passed'),
                ],
                default='current',
                max_length=20,
            ),
        ),
    ]
