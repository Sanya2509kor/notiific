"""Бизнес-логика ежедневника: расписание напоминаний, статусы, повторы, «тихие часы»."""
from __future__ import annotations

import logging
from datetime import datetime, time, timedelta

from django.db import transaction
from django.utils import timezone

from . import push
from .models import NotificationLog, Profile, PushSubscription, Task

logger = logging.getLogger(__name__)

MONTHS_GENITIVE = [
    '', 'января', 'февраля', 'марта', 'апреля', 'мая', 'июня',
    'июля', 'августа', 'сентября', 'октября', 'ноября', 'декабря',
]
WEEKDAYS_SHORT = ['Пн', 'Вт', 'Ср', 'Чт', 'Пт', 'Сб', 'Вс']
WEEKDAYS_FULL = ['Понедельник', 'Вторник', 'Среда', 'Четверг', 'Пятница', 'Суббота', 'Воскресенье']

REMIND_PRESETS = [
    (0, 'Вовремя'),
    (5, 'За 5 минут'),
    (10, 'За 10 минут'),
    (15, 'За 15 минут'),
    (30, 'За 30 минут'),
    (60, 'За 1 час'),
    (120, 'За 2 часа'),
    (1440, 'За 1 день'),
]
REPEAT_PRESETS = [
    (5, 'Каждые 5 минут'),
    (10, 'Каждые 10 минут'),
    (15, 'Каждые 15 минут'),
    (20, 'Каждые 20 минут'),
    (30, 'Каждые 30 минут'),
    (60, 'Каждый час'),
]

SNOOZE_MINUTES = 10
MIN_REMIND_BEFORE = 0
MAX_REMIND_BEFORE = 7 * 24 * 60
MIN_REPEAT_INTERVAL = 1
MAX_REPEAT_INTERVAL = 24 * 60


# ---------------------------------------------------------------------------
# Форматирование
# ---------------------------------------------------------------------------

def plural_ru(number: int, one: str, few: str, many: str) -> str:
    n = abs(int(number)) % 100
    if 11 <= n <= 19:
        return many
    n1 = n % 10
    if n1 == 1:
        return one
    if 2 <= n1 <= 4:
        return few
    return many


def format_minutes_ru(minutes: int) -> str:
    return f'{minutes} {plural_ru(minutes, "минуту", "минуты", "минут")}'


def format_remind_label(minutes: int) -> str:
    minutes = int(minutes)
    if minutes == 0:
        return 'Вовремя'
    if minutes % 1440 == 0:
        days = minutes // 1440
        return f'За {days} {plural_ru(days, "день", "дня", "дней")}'
    if minutes % 60 == 0:
        hours = minutes // 60
        return f'За {hours} {plural_ru(hours, "час", "часа", "часов")}'
    return f'За {format_minutes_ru(minutes)}'


def format_repeat_label(minutes: int) -> str:
    minutes = int(minutes)
    if minutes == 60:
        return 'Каждый час'
    if minutes == 1440:
        return 'Каждый день'
    if minutes % 60 == 0:
        hours = minutes // 60
        return f'Каждые {hours} {plural_ru(hours, "час", "часа", "часов")}'
    return f'Каждые {format_minutes_ru(minutes)}'


def format_dt_label(dt: datetime | None, now: datetime | None = None) -> str:
    """«сегодня в 14:25», «завтра в 09:00», «28 декабря в 10:00»."""
    if dt is None:
        return ''
    now = timezone.localtime(now or timezone.now())
    local = timezone.localtime(dt)
    delta_days = (local.date() - now.date()).days
    clock = local.strftime('%H:%M')
    if delta_days == 0:
        return f'сегодня в {clock}'
    if delta_days == 1:
        return f'завтра в {clock}'
    if delta_days == -1:
        return f'вчера в {clock}'
    day_label = f'{local.day} {MONTHS_GENITIVE[local.month]}'
    if local.year != now.year:
        day_label += f' {local.year}'
    return f'{day_label} в {clock}'


# ---------------------------------------------------------------------------
# Время и профиль
# ---------------------------------------------------------------------------

def get_profile(user) -> Profile:
    profile, _ = Profile.objects.get_or_create(user=user)
    return profile


def aware_dt(date_value, time_value: time) -> datetime:
    """Осознанное время в часовом поясе проекта (TIME_ZONE)."""
    naive = datetime.combine(date_value, time_value)
    return timezone.make_aware(naive, timezone.get_current_timezone())


def task_due_at(task: Task, profile: Profile | None = None) -> datetime:
    """Момент, к которому задача должна быть выполнена.

    Если время не указано, задачей «на весь день» считаем момент all_day_time
    (по умолчанию 09:00) из настроек пользователя.
    """
    profile = profile or get_profile(task.user)
    return aware_dt(task.date, task.due_time or profile.all_day_time)


def adjust_for_quiet_hours(dt: datetime, profile: Profile) -> datetime:
    """Переносит повторное напоминание, попавшее в «тихие часы», на их окончание."""
    if not profile.quiet_hours_enabled or profile.quiet_start == profile.quiet_end:
        return dt
    local = timezone.localtime(dt)
    current = local.time()
    start, end = profile.quiet_start, profile.quiet_end
    if start < end:
        if start <= current < end:
            return aware_dt(local.date(), end)
    else:  # окно через полночь, например 23:00–08:00
        if current >= start:
            return aware_dt(local.date() + timedelta(days=1), end)
        if current < end:
            return aware_dt(local.date(), end)
    return dt


# ---------------------------------------------------------------------------
# Планирование
# ---------------------------------------------------------------------------

def initial_schedule(task: Task, now: datetime | None = None) -> None:
    """Выставляет первое напоминание для запланированной задачи.

    Логика:
    * есть время «заранее» в будущем → сначала уведомление заранее;
    * время «заранее» уже прошло, но срок не наступил → уведомим в срок;
    * срок уже прошёл → напомним сразу и затем будем повторять.
    """
    if task.status != Task.Status.PLANNED:
        task.next_notify_at = None
        return
    now = now or timezone.now()
    profile = get_profile(task.user)
    due = task_due_at(task, profile)
    advance_at = due - timedelta(minutes=task.remind_before)
    if task.remind_before > 0 and advance_at > now:
        task.notify_stage = Task.Stage.ADVANCE
        task.next_notify_at = advance_at
    elif due > now:
        task.notify_stage = Task.Stage.DUE
        task.next_notify_at = due
    else:
        task.notify_stage = Task.Stage.REPEAT
        task.next_notify_at = now


def next_after_fire(task: Task, kind: str, now: datetime, profile: Profile) -> tuple[str, datetime]:
    """Определяет следующий этап и время уведомления после отправки текущего."""
    due = task_due_at(task, profile)
    interval = timedelta(minutes=max(MIN_REPEAT_INTERVAL, task.repeat_interval))
    if kind == Task.Stage.ADVANCE:
        if due > now:
            return Task.Stage.DUE, due
        return Task.Stage.REPEAT, adjust_for_quiet_hours(now + interval, profile)
    if kind == Task.Stage.SNOOZED and due > now:
        return Task.Stage.DUE, due
    return Task.Stage.REPEAT, adjust_for_quiet_hours(now + interval, profile)


def apply_status(task: Task, new_status: str, now: datetime | None = None) -> Task:
    """Переводит задачу в новый статус и обновляет расписание напоминаний."""
    if new_status not in Task.Status.values:
        raise ValueError(f'Неизвестный статус: {new_status}')
    now = now or timezone.now()
    if new_status == Task.Status.PLANNED:
        task.status = Task.Status.PLANNED
        task.started_at = None
        task.completed_at = None
        initial_schedule(task, now)
    elif new_status == Task.Status.IN_PROGRESS:
        if task.status != Task.Status.IN_PROGRESS:
            task.started_at = now
        task.status = Task.Status.IN_PROGRESS
        task.completed_at = None
        task.next_notify_at = None
    elif new_status == Task.Status.DONE:
        if task.status != Task.Status.DONE:
            task.completed_at = now
        task.status = Task.Status.DONE
        task.next_notify_at = None
    task.save()
    return task


def snooze_task(task: Task, minutes: int = SNOOZE_MINUTES, now: datetime | None = None) -> Task:
    """Откладывает напоминание на указанное число минут."""
    if task.status != Task.Status.PLANNED:
        raise ValueError('Отложить можно только запланированную задачу')
    now = now or timezone.now()
    task.next_notify_at = now + timedelta(minutes=max(1, minutes))
    task.notify_stage = Task.Stage.SNOOZED
    task.save(update_fields=['next_notify_at', 'notify_stage', 'updated_at'])
    return task


# ---------------------------------------------------------------------------
# Тексты и push
# ---------------------------------------------------------------------------

def _notes_snippet(task: Task, limit: int = 110) -> str:
    line = ' '.join((task.notes or '').split())
    if len(line) > limit:
        line = line[: limit - 1].rstrip() + '…'
    return line


def compose_notification(task: Task, kind: str, now: datetime, profile: Profile) -> tuple[str, str]:
    due = task_due_at(task, profile)
    has_time = task.due_time is not None
    time_label = task.due_time.strftime('%H:%M') if has_time else 'в течение дня'
    notes = _notes_snippet(task)
    title = task.title

    if kind == Task.Stage.ADVANCE:
        remaining = max(1, round((due - now).total_seconds() / 60))
        if has_time and remaining <= 12 * 60:
            head = f'Через {format_minutes_ru(remaining)}: {title}'
            body = f'Начало в {time_label}.'
        elif has_time:
            head = f'Скоро по плану: {title}'
            body = f'Начало в {time_label}.'
        else:
            head = f'Скоро по плану: {title}'
            body = 'Задача на весь день.'
        if notes:
            body = f'{body} {notes}'
        return head, body

    if kind == Task.Stage.DUE:
        head = f'Пора выполнять: {title}'
        lead = f'Начало в {time_label}.' if has_time else 'Задача на весь день.'
        body = f'{lead} {notes}' if notes else f'{lead} Нажмите «Начинаю», чтобы остановить повторы.'
        return head, body

    if kind == Task.Stage.REPEAT:
        head = f'Вы ещё не начали: {title}'
        lead = f'По плану в {time_label}.' if has_time else 'Задача на весь день.'
        return head, f'{lead} Нажмите «Начинаю», чтобы остановить повторы.'

    # SNOOZED
    head = f'Напоминание: {title}'
    if has_time and due > now:
        body = f'Начало в {time_label}. Нажмите «Начинаю», когда приступите.'
    elif notes:
        body = notes
    else:
        body = 'Нажмите «Начинаю», когда приступите.'
    return head, body


def build_push_payload(task: Task, log: NotificationLog, kind: str, profile: Profile) -> dict:
    url = f'/day/{task.date.isoformat()}/?task={task.pk}'
    return {
        'type': 'reminder',
        'log_id': log.pk,
        'task_id': task.pk,
        'kind': str(kind),
        'title': log.title,
        'body': log.body,
        'tag': f'notiific-task-{task.pk}-{log.pk}',
        'url': url,
        'action_token': str(profile.action_token),
        'actions': [
            {'action': 'start', 'title': 'Начинаю'},
            {'action': 'done', 'title': 'Готово'},
        ],
        'require_interaction': kind in (Task.Stage.DUE, Task.Stage.REPEAT),
    }


def send_push_to_user(user, payload: dict, log: NotificationLog | None = None) -> tuple[int, int]:
    """Рассылает payload на все активные подписки пользователя. Возвращает (всего, успешно)."""
    subscriptions = list(PushSubscription.objects.filter(user=user, active=True))
    now = timezone.now()
    ok = 0
    for subscription in subscriptions:
        success, status, error = push.send_web_push(subscription, payload)
        if success:
            ok += 1
            PushSubscription.objects.filter(pk=subscription.pk).update(
                failure_count=0, last_success_at=now, active=True
            )
        elif status in (404, 410):
            # Подписка отозвана браузером — удаляем.
            PushSubscription.objects.filter(pk=subscription.pk).delete()
        else:
            failures = subscription.failure_count + 1
            logger.warning('Push failed for subscription %s (status=%s): %s', subscription.pk, status, error)
            PushSubscription.objects.filter(pk=subscription.pk).update(
                failure_count=failures, active=failures < 8
            )
    if log is not None:
        log.push_total = len(subscriptions)
        log.push_ok = ok
        log.push_sent = ok > 0
        NotificationLog.objects.filter(pk=log.pk).update(
            push_total=log.push_total, push_ok=log.push_ok, push_sent=log.push_sent
        )
    return len(subscriptions), ok


def process_due_notifications(now: datetime | None = None, limit: int = 200) -> list[NotificationLog]:
    """Отправляет все напоминания, срок которых наступил. Возвращает список логов."""
    now = now or timezone.now()
    due_ids = list(
        Task.objects.filter(
            status=Task.Status.PLANNED,
            next_notify_at__isnull=False,
            next_notify_at__lte=now,
        )
        .order_by('next_notify_at')
        .values_list('pk', flat=True)[:limit]
    )
    fired: list[NotificationLog] = []
    for task_id in due_ids:
        claimed = None
        with transaction.atomic():
            try:
                task = Task.objects.select_for_update().select_related('user').get(pk=task_id)
            except Task.DoesNotExist:
                continue
            if (
                task.status != Task.Status.PLANNED
                or task.next_notify_at is None
                or task.next_notify_at > now
            ):
                continue
            profile = get_profile(task.user)
            kind = task.notify_stage
            title, body = compose_notification(task, kind, now, profile)
            new_stage, new_next = next_after_fire(task, kind, now, profile)
            task.notify_stage = new_stage
            task.next_notify_at = new_next
            task.notify_count += 1
            task.last_notified_at = now
            task.save(
                update_fields=[
                    'notify_stage', 'next_notify_at', 'notify_count',
                    'last_notified_at', 'updated_at',
                ]
            )
            log = NotificationLog.objects.create(
                user=task.user, task=task, kind=kind, title=title, body=body
            )
            payload = build_push_payload(task, log, kind, profile)
            claimed = (task, log, payload)

        if claimed is None:
            continue
        task, log, payload = claimed
        send_push_to_user(task.user, payload, log)
        logger.info(
            'Reminder fired: task=%s kind=%s log=%s push=%s/%s next=%s',
            task.pk, kind, log.pk, log.push_ok, log.push_total, task.next_notify_at,
        )
        fired.append(log)
    return fired


def send_test_notification(user) -> tuple[NotificationLog, int, int]:
    """Создаёт тестовое уведомление и отправляет его на все подписки пользователя."""
    log = NotificationLog.objects.create(
        user=user,
        kind=NotificationLog.Kind.TEST,
        title='Уведомления работают 🎉',
        body='Мы напомним о планах заранее и вовремя. Нажмите на уведомление, чтобы открыть ежедневник.',
    )
    payload = {
        'type': 'test',
        'log_id': log.pk,
        'title': log.title,
        'body': log.body,
        'tag': f'notiific-test-{log.pk}',
        'url': '/today/',
        'actions': [],
        'require_interaction': False,
    }
    total, ok = send_push_to_user(user, payload, log)
    return log, total, ok


def log_to_dict(log: NotificationLog) -> dict:
    url = '/today/'
    if log.task_id and log.task is not None:
        url = f'/day/{log.task.date.isoformat()}/?task={log.task_id}'
    return {
        'id': log.pk,
        'task_id': log.task_id,
        'kind': log.kind,
        'title': log.title,
        'body': log.body,
        'push_sent': log.push_sent,
        'url': url,
        'created_at': timezone.localtime(log.created_at).isoformat(),
        'created_ts': int(log.created_at.timestamp() * 1000),
    }


def task_to_dict(task: Task, now: datetime | None = None, profile: Profile | None = None) -> dict:
    now = now or timezone.now()
    profile = profile or get_profile(task.user)
    due = task_due_at(task, profile)
    overdue = task.status == Task.Status.PLANNED and due < now
    return {
        'id': task.pk,
        'title': task.title,
        'notes': task.notes,
        'date': task.date.isoformat(),
        'time': task.due_time.strftime('%H:%M') if task.due_time else None,
        'is_all_day': task.due_time is None,
        'priority': task.priority,
        'status': task.status,
        'remind_before': task.remind_before,
        'remind_label': format_remind_label(task.remind_before),
        'repeat_interval': task.repeat_interval,
        'repeat_label': format_repeat_label(task.repeat_interval),
        'due_ts': int(due.timestamp() * 1000),
        'overdue': overdue,
        'next_notify_at': timezone.localtime(task.next_notify_at).isoformat() if task.next_notify_at else None,
        'next_notify_ts': int(task.next_notify_at.timestamp() * 1000) if task.next_notify_at else None,
        'next_notify_label': format_dt_label(task.next_notify_at, now) if task.next_notify_at else None,
        'notify_stage': task.notify_stage,
        'notify_count': task.notify_count,
        'started_at': timezone.localtime(task.started_at).isoformat() if task.started_at else None,
        'started_ts': int(task.started_at.timestamp() * 1000) if task.started_at else None,
        'started_label': format_dt_label(task.started_at, now) if task.started_at else None,
        'completed_at': timezone.localtime(task.completed_at).isoformat() if task.completed_at else None,
        'completed_ts': int(task.completed_at.timestamp() * 1000) if task.completed_at else None,
        'completed_label': format_dt_label(task.completed_at, now) if task.completed_at else None,
        'created_at': timezone.localtime(task.created_at).isoformat(),
    }
