from datetime import time
from django.db import migrations


def seed(apps, schema_editor):
    Window = apps.get_model('orders', 'OrderingWindow')
    db = schema_editor.connection.alias
    for pk, meal, opens, closes, starts, ends in [
        (2, 'breakfast', time(20), time(5), time(6), time(7)),
        (3, 'lunch', time(9), time(13), time(14), time(15)),
        (1, 'dinner', time(12), time(17), time(18), time(19)),
    ]:
        Window.objects.using(db).get_or_create(meal=meal, defaults={ 'id': pk,
            'opens_at': opens, 'closes_at': closes, 'delivery_starts_at': starts,
            'delivery_ends_at': ends, 'enabled': True,
        })


def unseed(apps, schema_editor):
    apps.get_model('orders', 'OrderingWindow').objects.using(schema_editor.connection.alias).exclude(meal='dinner').delete()


class Migration(migrations.Migration):
    dependencies = [('orders', '0011_meal_service')]
    operations = [migrations.RunPython(seed, unseed)]
