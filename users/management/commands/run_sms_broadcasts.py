import os
from time import sleep

from django.core.management.base import BaseCommand, CommandError
from django.db import close_old_connections

from users.broadcasts import process_next_recipient


class Command(BaseCommand):
    help = 'Send queued SMS broadcasts and save each Text.lk submission outcome.'

    def add_arguments(self, parser):
        parser.add_argument('--once', action='store_true', help='Drain the current queue and exit.')

    def handle(self, *args, **options):
        api_key = os.environ.get('TEXT_LK_API_KEY')
        if not api_key:
            raise CommandError('Set TEXT_LK_API_KEY before starting the SMS broadcast worker.')
        while True:
            close_old_connections()
            if process_next_recipient(api_key):
                sleep(0.25)
            elif options['once']:
                return
            else:
                sleep(5)
