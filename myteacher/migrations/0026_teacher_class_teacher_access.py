from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('myteacher', '0025_alter_examroutine_group_name_and_more'),
    ]

    operations = [
        migrations.AddField(
            model_name='teacher',
            name='can_print_student_list',
            field=models.BooleanField(default=True, verbose_name='Student list print'),
        ),
        migrations.AddField(
            model_name='teacher',
            name='can_print_result_cards',
            field=models.BooleanField(default=True, verbose_name='Result card print'),
        ),
        migrations.AddField(
            model_name='teacher',
            name='can_print_custom_result_cards',
            field=models.BooleanField(default=True, verbose_name='Custom result card print'),
        ),
        migrations.AddField(
            model_name='teacher',
            name='can_view_student_credentials',
            field=models.BooleanField(default=True, verbose_name='Student credential'),
        ),
        migrations.AddField(
            model_name='teacher',
            name='can_generate_admit_cards',
            field=models.BooleanField(default=True, verbose_name='Admit card'),
        ),
        migrations.AddField(
            model_name='teacher',
            name='can_generate_seat_plans',
            field=models.BooleanField(default=True, verbose_name='Seat plan'),
        ),
        migrations.AddField(
            model_name='teacher',
            name='can_print_id_cards',
            field=models.BooleanField(default=True, verbose_name='ID card'),
        ),
        migrations.AddField(
            model_name='teacher',
            name='can_print_result_summary',
            field=models.BooleanField(default=True, verbose_name='Class result summary print'),
        ),
    ]
