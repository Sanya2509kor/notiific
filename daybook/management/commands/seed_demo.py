from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from django.utils import timezone

from daybook.models import Task
from daybook.services import apply_status, initial_schedule

DEMO_USERNAME = 'demo'
DEMO_PASSWORD = 'demo12345'


class Command(BaseCommand):
    help = 'Создаёт демо-аккаунт (demo / demo12345) с примерами планов для быстрого знакомства'

    def add_arguments(self, parser):
        parser.add_argument('--reset', action='store_true', help='Удалить старые задачи демо-аккаунта')

    def handle(self, *args, **options):
        User = get_user_model()
        user, created = User.objects.get_or_create(
            username=DEMO_USERNAME,
            defaults={'email': 'demo@notiific.app'},
        )
        if created:
            user.set_password(DEMO_PASSWORD)
            user.save()
        if Task.objects.filter(user=user).exists() and not options['reset']:
            self.stdout.write(self.style.WARNING(
                'Демо-аккаунт уже существует. Используйте --reset, чтобы пересоздать его планы.'
            ))
            return
        Task.objects.filter(user=user).delete()

        now = timezone.now()

        def when(delta):
            local = timezone.localtime(now + delta)
            return local.date(), local.time().replace(second=0, microsecond=0)

        def make(title, notes, delta, **kwargs):
            d, t = when(delta)
            task = Task(user=user, title=title, notes=notes, date=d, due_time=t, **kwargs)
            initial_schedule(task, now)
            task.save()
            return task

        # Просроченная задача — покажет, как выглядят повторные напоминания.
        overdue = make(
            'Оплатить интернет', 'Личный кабинет провайдера, карта •• 4417.',
            timedelta(minutes=-35), priority=Task.Priority.HIGH, remind_before=15, repeat_interval=10,
        )
        apply_status(overdue, Task.Status.PLANNED, now)

        done = make(
            'Утренняя зарядка', '15 минут растяжки и стакан воды.',
            timedelta(hours=-4), priority=Task.Priority.LOW, remind_before=10, repeat_interval=15,
        )
        apply_status(done, Task.Status.DONE, now - timedelta(hours=3, minutes=40))

        make(
            'Созвон с командой', 'Обсудить сроки, бюджет и распределение задач на неделю.',
            timedelta(minutes=25), priority=Task.Priority.HIGH, remind_before=15, repeat_interval=10,
        )
        make(
            'Забрать посылку из пункта выдачи', 'Код получения — в SMS. Не забудьте паспорт.',
            timedelta(hours=3), priority=Task.Priority.NORMAL, remind_before=30, repeat_interval=15,
        )

        # Задача на весь день (без времени).
        local_today = timezone.localtime(now).date()
        all_day = Task(
            user=user,
            title='Выпить 8 стаканов воды',
            notes='Отмечайте каждый стакан — к вечеру должно быть 8.',
            date=local_today,
            due_time=None,
            priority=Task.Priority.NORMAL,
            remind_before=15,
            repeat_interval=30,
        )
        initial_schedule(all_day, now)
        all_day.save()

        # План на завтра.
        tomorrow = timezone.localtime(now + timedelta(days=1)).date()
        tomorrow_task = Task(
            user=user,
            title='Прогулка в парке',
            notes='Хотя бы 40 минут без телефона.',
            date=tomorrow,
            due_time=timezone.localtime(now).replace(hour=18, minute=30, second=0, microsecond=0).time(),
            priority=Task.Priority.NORMAL,
            remind_before=30,
            repeat_interval=15,
        )
        initial_schedule(tomorrow_task, now)
        tomorrow_task.save()

        self.stdout.write(self.style.SUCCESS(
            f'Демо-аккаунт готов: логин {DEMO_USERNAME}, пароль {DEMO_PASSWORD}'
        ))
