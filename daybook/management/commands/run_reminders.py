import logging
import time

from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import close_old_connections

from daybook.services import process_due_notifications

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = 'Запускает фоновый планировщик напоминаний (цикл с проверкой каждые N секунд)'

    def add_arguments(self, parser):
        parser.add_argument(
            '--interval', type=int, default=settings.REMINDER_TICK_SECONDS,
            help='Интервал проверки в секундах (по умолчанию %(default)s)',
        )
        parser.add_argument('--once', action='store_true', help='Выполнить один проход и выйти')

    def handle(self, *args, **options):
        interval = max(2, int(options['interval']))
        once = options['once']
        self.stdout.write(self.style.SUCCESS(
            f'Планировщик напоминаний запущен (проверка каждые {interval} с). Ctrl+C — остановить.'
        ))
        try:
            while True:
                close_old_connections()
                try:
                    fired = process_due_notifications()
                    for log in fired:
                        self.stdout.write(
                            f'[{log.created_at:%H:%M:%S}] #{log.pk} {log.kind}: {log.title} '
                            f'(push {log.push_ok}/{log.push_total})'
                        )
                except Exception:
                    logger.exception('Ошибка в планировщике напоминаний')
                if once:
                    break
                time.sleep(interval)
        except KeyboardInterrupt:
            self.stdout.write('\nПланировщик остановлен.')
