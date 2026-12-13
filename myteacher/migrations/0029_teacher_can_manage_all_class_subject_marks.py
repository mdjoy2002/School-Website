from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('myteacher', '0028_teacher_can_use_manual_asr'),
    ]

    operations = [
        migrations.AddField(
            model_name='teacher',
            name='can_manage_all_class_subject_marks',
            field=models.BooleanField(
                default=False,
                help_text='Allow this class teacher to enter/update marks for every subject in their assigned class.',
                verbose_name='All class subject marks',
            ),
        ),
    ]
