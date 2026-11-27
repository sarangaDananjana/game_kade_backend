from datetime import timedelta

from django.core.management.base import BaseCommand
from django.utils import timezone

from monitoring.models import ApiRequest


class Command(BaseCommand):
    help = 'Delete API monitoring records older than seven days.'

    def handle(self, *args, **options):
        expired = ApiRequest.objects.filter(created_at__lt=timezone.now() - timedelta(days=7))
        deleted = 0
        while ids := list(expired.order_by('created_at', 'pk').values_list('pk', flat=True)[:5000]):
            count, _ = ApiRequest.objects.filter(pk__in=ids).delete()
            deleted += count
        self.stdout.write(f'Deleted {deleted} expired API monitoring records.')
