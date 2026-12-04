from django.db import migrations, models
from django.db.models import Count


def remove_duplicate_daily_ips(apps, schema_editor):
    DailyVisitor = apps.get_model('main_app', 'DailyVisitor')
    database = schema_editor.connection.alias
    duplicate_groups = (
        DailyVisitor.objects.using(database)
        .values('date', 'ip_address')
        .annotate(record_count=Count('pk'))
        .filter(record_count__gt=1)
    )
    for duplicate in duplicate_groups.iterator():
        record_ids = list(
            DailyVisitor.objects.using(database)
            .filter(date=duplicate['date'], ip_address=duplicate['ip_address'])
            .order_by('pk')
            .values_list('pk', flat=True)
        )
        DailyVisitor.objects.using(database).filter(pk__in=record_ids[1:]).delete()


class Migration(migrations.Migration):

    dependencies = [
        ('main_app', '0057_admissionapplysettings_fee_charge_items'),
    ]

    operations = [
        migrations.AlterUniqueTogether(
            name='dailyvisitor',
            unique_together=set(),
        ),
        migrations.RunPython(remove_duplicate_daily_ips, migrations.RunPython.noop),
        migrations.RemoveIndex(
            model_name='dailyvisitor',
            name='main_app_daily_vis_idx',
        ),
        migrations.AddConstraint(
            model_name='dailyvisitor',
            constraint=models.UniqueConstraint(
                fields=('date', 'ip_address'),
                name='main_app_daily_ip_date_uniq',
            ),
        ),
    ]
