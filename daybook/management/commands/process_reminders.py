from django.core.management.base import BaseCommand
from django.utils import timezone

from daybook.services import process_due_notifications


class Command(BaseCommand):
    help = 'Один раз обрабатывает все наступившие напоминания (для cron / планировщика ОС)'

    def handle(self, *args, **options):
        started = timezone.now()
        fired = process_due_notifications(started)
        if fired:
            self.stdout.write(self.style.SUCCESS(f'Отправлено напоминаний: {len(fired)}'))
            for log in fired:
                self.stdout.write(f'  #{log.pk} [{log.kind}] {log.title} (push: {log.push_ok}/{log.push_total})')
        else:
            self.stdout.write('Напоминаний к отправке нет.')
