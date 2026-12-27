from django.conf import settings
from django.core.management.base import BaseCommand

from daybook import push


class Command(BaseCommand):
    help = 'Создаёт (или пересоздаёт) VAPID-ключи для Web Push в .vapid_keys.json'

    def add_arguments(self, parser):
        parser.add_argument(
            '--force', action='store_true',
            help='Пересоздать ключи. Внимание: старые push-подписки перестанут работать.',
        )

    def handle(self, *args, **options):
        try:
            data = push.generate_vapid_keys(force=options['force'])
        except RuntimeError as exc:
            self.stderr.write(self.style.ERROR(str(exc)))
            return
        self.stdout.write(self.style.SUCCESS('VAPID-ключи готовы.'))
        self.stdout.write(f'  Файл: {settings.VAPID_KEYS_FILE}')
        self.stdout.write(f'  Публичный ключ: {data["public_key"]}')
