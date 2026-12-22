import django.db.models.deletion
import django.utils.timezone
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('main_app', '0064_teacher_blood_group_teacher_current_address_and_more'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name='SchoolPad',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('title', models.CharField(max_length=200, verbose_name='পদ/শিরোনাম')),
                ('department', models.CharField(blank=True, max_length=150, verbose_name='শাখা')),
                ('memo_number', models.CharField(blank=True, max_length=100, verbose_name='স্মারক নম্বর')),
                ('pad_date', models.DateField(default=django.utils.timezone.localdate, verbose_name='তারিখ')),
                ('recipient', models.CharField(blank=True, max_length=150, verbose_name='প্রতি')),
                ('subject', models.CharField(blank=True, max_length=250, verbose_name='বিষয়')),
                ('body', models.TextField(verbose_name='School Pad-এর বিবরণ')),
                ('pdf_file', models.FileField(blank=True, upload_to='school_pads/', verbose_name='Generated PDF')),
                ('show_on_ticker', models.BooleanField(default=False, verbose_name='নিউজ টিকারে দেখাবে')),
                ('show_on_dashboard', models.BooleanField(default=True, verbose_name='নোটিশ বোর্ডে দেখাবে')),
                ('is_new', models.BooleanField(default=True, verbose_name='নতুন নোটিশ')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('created_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='school_pads', to=settings.AUTH_USER_MODEL)),
                ('published_notice', models.OneToOneField(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='school_pad', to='main_app.notice', verbose_name='Published Notice')),
            ],
            options={
                'verbose_name': 'School Pad',
                'verbose_name_plural': 'School Pads',
                'ordering': ['-updated_at', '-created_at'],
            },
        ),
    ]
