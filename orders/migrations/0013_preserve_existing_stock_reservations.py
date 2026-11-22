from zoneinfo import ZoneInfo
from django.db import migrations


def preserve(apps, schema_editor):
    Order = apps.get_model('orders', 'Order')
    orders = Order.objects.using(schema_editor.connection.alias).filter(service_date__isnull=True)
    local_zone = ZoneInfo('Asia/Colombo')
    for order in orders.iterator(chunk_size=1000):
        order.service_date = order.created_at.astimezone(local_zone).date()
        order.stock_reserved = order.status != 'cancelled'
        order.save(update_fields=['service_date', 'stock_reserved'])


class Migration(migrations.Migration):
    dependencies = [('orders', '0012_seed_meal_windows')]
    operations = [migrations.RunPython(preserve, migrations.RunPython.noop)]
