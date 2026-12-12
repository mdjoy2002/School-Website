from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('myteacher', '0026_teacher_class_teacher_access'),
    ]

    operations = [
        migrations.CreateModel(
            name='ClassTeacherAccess',
            fields=[],
            options={
                'verbose_name': 'Class Teacher Permission',
                'verbose_name_plural': 'Class Teacher Permissions',
                'proxy': True,
                'indexes': [],
                'constraints': [],
            },
            bases=('myteacher.teacher',),
        ),
    ]
