"""Бизнес-логика ежедневника: расписание напоминаний, статусы, повторы, «тихие часы»."""
from __future__ import annotations

import calendar
import logging
from datetime import date, datetime, time, timedelta

from django.db import transaction
from django.db.models import Min, Q
from django.utils import timezone

from . import push
from .models import NotificationLog, Profile, PushSubscription, Task, TaskPack, TaskSeries

logger = logging.getLogger(__name__)

MONTHS_GENITIVE = [
    '', 'января', 'февраля', 'марта', 'апреля', 'мая', 'июня',
    'июля', 'августа', 'сентября', 'октября', 'ноября', 'декабря',
]
WEEKDAYS_SHORT = ['Пн', 'Вт', 'Ср', 'Чт', 'Пт', 'Сб', 'Вс']
WEEKDAYS_FULL = ['Понедельник', 'Вторник', 'Среда', 'Четверг', 'Пятница', 'Суббота', 'Воскресенье']
WEEKDAYS_DATIVE = [
    'понедельникам', 'вторникам', 'средам', 'четвергам',
    'пятницам', 'субботам', 'воскресеньям',
]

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

RECURRENCE_PRESETS = [
    ('none', 'Не повторяется'),
    (TaskSeries.Recurrence.DAILY, 'Каждый день'),
    (TaskSeries.Recurrence.WEEKDAYS, 'По будням (Пн–Пт)'),
    (TaskSeries.Recurrence.WEEKLY, 'Каждую неделю'),
    (TaskSeries.Recurrence.MONTHLY, 'Каждый месяц'),
]
RECURRENCE_LABELS = {
    TaskSeries.Recurrence.DAILY: 'Каждый день',
    TaskSeries.Recurrence.WEEKDAYS: 'По будням',
    TaskSeries.Recurrence.WEEKLY: 'Каждую неделю',
    TaskSeries.Recurrence.MONTHLY: 'Каждый месяц',
}
# На сколько дней вперёд создаются вхождения повторяющихся планов.
SERIES_HORIZON_DAYS = 90
# Планировщик досоздаёт вхождения, когда до конца созданного осталось меньше этого.
SERIES_REFILL_DAYS = 60
# Предел досоздания при просмотре далёких дат (календарь, переход по дате).
SERIES_MAX_HORIZON_DAYS = 366
SERIES_TEMPLATE_FIELDS = ('title', 'notes', 'due_time', 'priority', 'remind_before', 'repeat_interval')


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


def format_recurrence_label(recurrence: str) -> str:
    return RECURRENCE_LABELS.get(recurrence, '')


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

def initial_schedule(task: Task, now: datetime | None = None, profile: Profile | None = None) -> None:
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
    profile = profile or get_profile(task.user)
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


# ---------------------------------------------------------------------------
# Повторяющиеся планы
# ---------------------------------------------------------------------------

def iter_occurrence_dates(anchor: date, recurrence: str, range_start: date, range_end: date):
    """Даты повторений серии в диапазоне [range_start, range_end] включительно."""
    if recurrence not in TaskSeries.Recurrence.values:
        return
    start = max(range_start, anchor)
    if start > range_end:
        return
    if recurrence == TaskSeries.Recurrence.DAILY:
        current = start
        while current <= range_end:
            yield current
            current += timedelta(days=1)
    elif recurrence == TaskSeries.Recurrence.WEEKDAYS:
        current = start
        while current <= range_end:
            if current.weekday() < 5:
                yield current
            current += timedelta(days=1)
    elif recurrence == TaskSeries.Recurrence.WEEKLY:
        # Тот же день недели, что и у первого дня серии.
        offset = (anchor.weekday() - start.weekday()) % 7
        current = start + timedelta(days=offset)
        while current <= range_end:
            yield current
            current += timedelta(days=7)
    elif recurrence == TaskSeries.Recurrence.MONTHLY:
        # То же число месяца; в коротких месяцах — последний день.
        year, month = start.year, start.month
        while True:
            last_day = calendar.monthrange(year, month)[1]
            current = date(year, month, min(anchor.day, last_day))
            if current > range_end:
                break
            if current >= start:
                yield current
            month += 1
            if month > 12:
                month = 1
                year += 1


def materialize_series(series: TaskSeries, now: datetime | None = None,
                       horizon_days: int = SERIES_HORIZON_DAYS) -> list[Task]:
    """Создаёт недостающие вхождения серии вплоть до горизонта.

    Прошедшие даты не создаются: повторение начинается с сегодняшнего дня
    (или с первого дня серии, если он в будущем).
    """
    now = now or timezone.now()
    today = timezone.localdate(now)
    target = today + timedelta(days=horizon_days)
    if series.start_date > target:
        target = series.start_date
    if series.generated_until is None:
        first = max(series.start_date, today)
    else:
        first = max(series.start_date, series.generated_until + timedelta(days=1), today)
        if first > target:
            return []
    existing_dates = set(
        Task.objects.filter(series=series, date__gte=first, date__lte=target)
        .values_list('date', flat=True)
    )
    profile = get_profile(series.user)
    created: list[Task] = []
    for occurrence_date in iter_occurrence_dates(series.start_date, series.recurrence, first, target):
        if occurrence_date in existing_dates:
            continue
        task = Task(
            user=series.user,
            series=series,
            title=series.title,
            notes=series.notes,
            date=occurrence_date,
            due_time=series.due_time,
            priority=series.priority,
            status=Task.Status.PLANNED,
            remind_before=series.remind_before,
            repeat_interval=series.repeat_interval,
        )
        initial_schedule(task, now, profile)
        task.save()
        created.append(task)
    if series.generated_until != target:
        series.generated_until = target
        series.save(update_fields=['generated_until', 'updated_at'])
    return created


def create_series_task(user, cleaned: dict, recurrence: str,
                       now: datetime | None = None) -> tuple[TaskSeries, Task | None]:
    """Создаёт повторяющийся план и возвращает (серию, первое вхождение)."""
    now = now or timezone.now()
    with transaction.atomic():
        series = TaskSeries.objects.create(
            user=user,
            title=cleaned['title'],
            notes=cleaned.get('notes', ''),
            due_time=cleaned.get('due_time'),
            priority=cleaned.get('priority', Task.Priority.NORMAL),
            remind_before=cleaned['remind_before'],
            repeat_interval=cleaned['repeat_interval'],
            recurrence=recurrence,
            start_date=cleaned['date'],
            generated_until=cleaned['date'] - timedelta(days=1),
        )
        materialize_series(series, now)
        first = (
            series.occurrences.filter(date=series.start_date).first()
            or series.occurrences.order_by('date', 'due_time', 'pk').first()
        )
        return series, first


def ensure_series_materialized(now: datetime | None = None) -> int:
    """Досоздаёт вхождения всех серий, у которых заканчивается горизонт."""
    now = now or timezone.now()
    threshold = timezone.localdate(now) + timedelta(days=SERIES_REFILL_DAYS)
    series_qs = TaskSeries.objects.filter(
        Q(generated_until__isnull=True) | Q(generated_until__lt=threshold)
    ).select_related('user')
    created = 0
    for series in series_qs:
        created += len(materialize_series(series, now, SERIES_HORIZON_DAYS))
    return created


def ensure_series_for_range(user, range_end: date, now: datetime | None = None) -> int:
    """Досоздаёт вхождения серий пользователя до конца запрошенного диапазона дат."""
    now = now or timezone.now()
    today = timezone.localdate(now)
    if range_end < today:
        return 0
    horizon = min(
        max(SERIES_HORIZON_DAYS, (range_end - today).days),
        SERIES_MAX_HORIZON_DAYS,
    )
    series_qs = TaskSeries.objects.filter(
        Q(generated_until__isnull=True) | Q(generated_until__lt=range_end),
        user=user,
    ).select_related('user')
    created = 0
    for series in series_qs:
        created += len(materialize_series(series, now, horizon))
    return created


def expire_missed_series_tasks(now: datetime | None = None) -> int:
    """Прошедшие вхождения повторяющихся планов, которые не выполнили, становятся «Пропущено».

    Напоминания по ним прекращаются: следующий повтор придёт уже в свой день.
    """
    now = now or timezone.now()
    today = timezone.localdate(now)
    return Task.objects.filter(
        series__isnull=False,
        date__lt=today,
        status__in=[Task.Status.PLANNED, Task.Status.IN_PROGRESS],
    ).update(status=Task.Status.MISSED, next_notify_at=None, updated_at=now)


def _copy_series_fields(task: Task, series: TaskSeries) -> None:
    for field in SERIES_TEMPLATE_FIELDS:
        setattr(task, field, getattr(series, field))


def _stop_series(task: Task, cleaned: dict, now: datetime) -> tuple[Task, bool]:
    """Превращает вхождение серии в обычный план: повторы прекращаются."""
    series = task.series
    profile = get_profile(task.user)
    today = timezone.localdate(now)
    timing_changed = False
    with transaction.atomic():
        # Будущие запланированные вхождения больше не нужны (кроме редактируемого).
        Task.objects.filter(
            series=series, date__gte=today, status=Task.Status.PLANNED
        ).exclude(pk=task.pk).delete()
        # Оставшиеся вхождения (история и само вхождение) отвязываем от серии.
        Task.objects.filter(series=series).update(series=None)
        series.delete()
        task.refresh_from_db()
        for field, value in cleaned.items():
            # recurrence снимаем (серия удаляется), date не трогаем — вхождение
            # остаётся на своём дне, даже если «первый день» серии был другим.
            if field in ('recurrence', 'date'):
                continue
            if getattr(task, field) != value:
                if field in ('due_time', 'remind_before', 'repeat_interval'):
                    timing_changed = True
                setattr(task, field, value)
        if task.status == Task.Status.PLANNED and timing_changed:
            initial_schedule(task, now, profile)
        task.save()
    return task, timing_changed


def _reschedule_series(series: TaskSeries, recurrence: str, start_date: date,
                       cleaned: dict, now: datetime) -> None:
    """Пересоздаёт будущие вхождения серии по новому расписанию.

    Выполненные и начатые будущие вхождения сохраняются и получают новые поля
    шаблона; запланированные — удаляются и создаются заново по новым датам.
    """
    today = timezone.localdate(now)
    for field in SERIES_TEMPLATE_FIELDS:
        if field in cleaned:
            setattr(series, field, cleaned[field])
    series.recurrence = recurrence
    series.start_date = start_date
    series.generated_until = start_date - timedelta(days=1)
    series.save()
    kept_ids = list(
        Task.objects.filter(series=series, date__gte=today)
        .exclude(status=Task.Status.PLANNED)
        .values_list('pk', flat=True)
    )
    Task.objects.filter(
        series=series, date__gte=today, status=Task.Status.PLANNED
    ).delete()
    materialize_series(series, now)
    for occurrence in Task.objects.filter(pk__in=kept_ids):
        _copy_series_fields(occurrence, series)
        occurrence.save()


def _apply_series_template_edits(series: TaskSeries, cleaned: dict, now: datetime) -> bool:
    """Обновляет поля шаблона серии и её будущие вхождения. Возвращает, менялось ли время."""
    profile = get_profile(series.user)
    today = timezone.localdate(now)
    time_changed = any(
        field in cleaned and cleaned[field] != getattr(series, field)
        for field in ('due_time', 'remind_before', 'repeat_interval')
    )
    for field in SERIES_TEMPLATE_FIELDS:
        if field in cleaned:
            setattr(series, field, cleaned[field])
    series.save()
    future = list(Task.objects.filter(series=series, date__gte=today))
    for occurrence in future:
        _copy_series_fields(occurrence, series)
        if occurrence.status == Task.Status.PLANNED and time_changed:
            initial_schedule(occurrence, now, profile)
        occurrence.save()
    return time_changed


def _occurrence_after_reschedule(series: TaskSeries, old_task_id: int, old_task_date: date,
                                 now: datetime) -> Task | None:
    today = timezone.localdate(now)
    result = Task.objects.filter(pk=old_task_id).first()
    if result is None:
        result = (
            series.occurrences.filter(date=old_task_date).first()
            or series.occurrences.filter(date__gte=max(today, old_task_date))
            .order_by('date', 'due_time', 'pk').first()
            or series.occurrences.order_by('date', 'due_time', 'pk').first()
        )
    elif result.date < today:
        _copy_series_fields(result, series)
        result.save()
    return result


def _update_pack_occurrence(task: Task, cleaned: dict, now: datetime) -> tuple[Task | None, bool]:
    """Редактирование вхождения задания из пачки.

    Повторение и первый день — общие для пачки, поэтому их изменение
    пересчитывает расписание всех её заданий. Остальные поля меняются только
    у текущего задания. «Не повторяется» убирает это задание из пачки.
    """
    series = task.series
    pack = series.pack
    today = timezone.localdate(now)
    recurrence_in = cleaned.get('recurrence')
    if recurrence_in == 'none':
        return _stop_series(task, cleaned, now)

    new_start = cleaned.get('date', series.start_date)
    new_recurrence = recurrence_in or series.recurrence
    schedule_changed = new_recurrence != series.recurrence or new_start != series.start_date

    if schedule_changed:
        old_task_id = task.pk
        old_task_date = task.date
        with transaction.atomic():
            pack.recurrence = new_recurrence
            pack.start_date = new_start
            pack.save(update_fields=['recurrence', 'start_date', 'updated_at'])
            for sibling in TaskSeries.objects.filter(pack=pack).order_by('pk'):
                fields = cleaned if sibling.pk == series.pk else {}
                _reschedule_series(sibling, new_recurrence, new_start, fields, now)
            # В цикле пересчитывались отдельные экземпляры серий — обновляем
            # текущую серию, чтобы вернуть вхождение с актуальным расписанием.
            series.refresh_from_db()
            result = _occurrence_after_reschedule(series, old_task_id, old_task_date, now)
        return result, True

    time_changed = _apply_series_template_edits(series, cleaned, now)
    task.refresh_from_db()
    if task.date < today:
        _copy_series_fields(task, series)
        task.save()
    return task, time_changed


def update_series_occurrence(task: Task, cleaned: dict,
                             now: datetime | None = None) -> tuple[Task | None, bool]:
    """Применяет изменения к повторяющемуся плану через одно из его вхождений.

    Возвращает (актуальное вхождение для ответа, было ли перепланирование).
    """
    now = now or timezone.now()
    series = task.series
    today = timezone.localdate(now)

    recurrence_in = cleaned.get('recurrence')
    if recurrence_in == 'none':
        return _stop_series(task, cleaned, now)

    if series.pack_id:
        return _update_pack_occurrence(task, cleaned, now)

    new_start = cleaned.get('date', series.start_date)
    new_recurrence = recurrence_in or series.recurrence
    schedule_changed = (
        new_recurrence != series.recurrence
        or new_start != series.start_date
    )

    if schedule_changed:
        old_task_id = task.pk
        old_task_date = task.date
        with transaction.atomic():
            _reschedule_series(series, new_recurrence, new_start, cleaned, now)
            result = _occurrence_after_reschedule(series, old_task_id, old_task_date, now)
        return result, True

    time_changed = _apply_series_template_edits(series, cleaned, now)
    task.refresh_from_db()
    if task.date < today:
        _copy_series_fields(task, series)
        task.save()
    return task, time_changed


def convert_task_to_series(task: Task, cleaned: dict, recurrence: str,
                           now: datetime | None = None) -> tuple[Task, bool]:
    """Включает повторение у обычного плана: создаёт серию и следующие вхождения."""
    now = now or timezone.now()
    profile = get_profile(task.user)
    timing_changed = False
    for field, value in cleaned.items():
        if field == 'recurrence':
            continue
        if getattr(task, field) != value:
            if field in ('date', 'due_time', 'remind_before', 'repeat_interval'):
                timing_changed = True
            setattr(task, field, value)
    with transaction.atomic():
        series = TaskSeries.objects.create(
            user=task.user,
            title=task.title,
            notes=task.notes,
            due_time=task.due_time,
            priority=task.priority,
            remind_before=task.remind_before,
            repeat_interval=task.repeat_interval,
            recurrence=recurrence,
            start_date=task.date,
            generated_until=task.date - timedelta(days=1),
        )
        task.series = series
        if task.status == Task.Status.PLANNED:
            initial_schedule(task, now, profile)
        task.save()
        materialize_series(series, now)
    return task, timing_changed or task.status == Task.Status.PLANNED


def delete_task(task: Task, scope: str = 'single') -> int:
    """Удаляет одно вхождение ('single') или всю серию повторений ('series')."""
    if scope == 'series' and task.series_id:
        series = task.series
        count = series.occurrences.count()
        series.delete()
        return count
    task.delete()
    return 1


# ---------------------------------------------------------------------------
# Пачки дел: именованные списки повторяющихся заданий
# ---------------------------------------------------------------------------

def create_pack(user, name: str, recurrence: str, start_date: date,
                now: datetime | None = None) -> TaskPack:
    return TaskPack.objects.create(
        user=user, name=name, recurrence=recurrence, start_date=start_date
    )


def update_pack(pack: TaskPack, *, name: str | None = None, recurrence: str | None = None,
                start_date: date | None = None,
                now: datetime | None = None) -> tuple[TaskPack, bool]:
    """Меняет название и/или общее расписание пачки.

    Возвращает (пачка, пересчитывалось ли расписание заданий).
    """
    now = now or timezone.now()
    schedule_changed = (
        (recurrence is not None and recurrence != pack.recurrence)
        or (start_date is not None and start_date != pack.start_date)
    )
    with transaction.atomic():
        if name is not None:
            pack.name = name
        if recurrence is not None:
            pack.recurrence = recurrence
        if start_date is not None:
            pack.start_date = start_date
        pack.save()
        if schedule_changed:
            for series in TaskSeries.objects.filter(pack=pack).order_by('pk'):
                _reschedule_series(series, pack.recurrence, pack.start_date, {}, now)
    return pack, schedule_changed


def create_pack_item(pack: TaskPack, cleaned: dict, now: datetime | None = None) -> TaskSeries:
    """Добавляет задание в пачку: создаёт серию с общим расписанием пачки."""
    now = now or timezone.now()
    with transaction.atomic():
        series = TaskSeries.objects.create(
            user=pack.user,
            pack=pack,
            title=cleaned['title'],
            notes=cleaned.get('notes', ''),
            due_time=cleaned.get('due_time'),
            priority=cleaned.get('priority', Task.Priority.NORMAL),
            remind_before=cleaned['remind_before'],
            repeat_interval=cleaned['repeat_interval'],
            recurrence=pack.recurrence,
            start_date=pack.start_date,
            generated_until=pack.start_date - timedelta(days=1),
        )
        materialize_series(series, now)
        return series


def update_pack_item(series: TaskSeries, cleaned: dict,
                     now: datetime | None = None) -> tuple[TaskSeries, bool]:
    """Меняет поля одного задания пачки (кроме общего повторения и первого дня)."""
    now = now or timezone.now()
    with transaction.atomic():
        time_changed = _apply_series_template_edits(series, cleaned, now)
    return series, time_changed


def delete_pack(pack: TaskPack) -> int:
    """Удаляет пачку вместе со всеми заданиями и их вхождениями. Возвращает число задач."""
    count = Task.objects.filter(series__pack=pack).count()
    pack.delete()
    return count


def pack_item_to_dict(series: TaskSeries, now: datetime | None = None,
                      next_date: date | None = None) -> dict:
    return {
        'id': series.pk,
        'series_id': series.pk,
        'pack_id': series.pack_id,
        'title': series.title,
        'notes': series.notes,
        'time': series.due_time.strftime('%H:%M') if series.due_time else None,
        'is_all_day': series.due_time is None,
        'priority': series.priority,
        'recurrence': series.recurrence,
        'recurrence_label': format_recurrence_label(series.recurrence),
        'start_date': series.start_date.isoformat(),
        'remind_before': series.remind_before,
        'remind_label': format_remind_label(series.remind_before),
        'repeat_interval': series.repeat_interval,
        'repeat_label': format_repeat_label(series.repeat_interval),
        'next_date': next_date.isoformat() if next_date else None,
        'created_at': timezone.localtime(series.created_at).isoformat(),
    }


def pack_to_dict(pack: TaskPack, now: datetime | None = None) -> dict:
    now = now or timezone.now()
    today = timezone.localdate(now)
    series_list = list(pack.series.all().order_by('created_at', 'pk'))
    next_dates: dict[int, date] = {}
    if series_list:
        rows = (
            Task.objects.filter(series_id__in=[s.pk for s in series_list], date__gte=today)
            .values('series_id')
            .annotate(first_date=Min('date'))
        )
        next_dates = {row['series_id']: row['first_date'] for row in rows}
    items = [pack_item_to_dict(s, now, next_dates.get(s.pk)) for s in series_list]
    items.sort(key=lambda item: (
        item['time'] is None, item['time'] or '', item['created_at'], item['id'],
    ))
    return {
        'id': pack.pk,
        'name': pack.name,
        'recurrence': pack.recurrence,
        'recurrence_label': format_recurrence_label(pack.recurrence),
        'start_date': pack.start_date.isoformat(),
        'task_count': len(items),
        'items': items,
        'created_at': timezone.localtime(pack.created_at).isoformat(),
    }


def standalone_series_to_dict(series: TaskSeries, now: datetime | None = None,
                              profile: Profile | None = None) -> dict:
    """Отдельный повторяющийся план (не из пачки) с ближайшим вхождением для редактирования."""
    now = now or timezone.now()
    profile = profile or get_profile(series.user)
    today = timezone.localdate(now)
    occurrence = (
        series.occurrences.filter(date__gte=today)
        .order_by('date', 'due_time', 'pk').first()
    )
    if occurrence is None:
        materialize_series(series, now)
        occurrence = (
            series.occurrences.filter(date__gte=today)
            .order_by('date', 'due_time', 'pk').first()
        )
    if occurrence is None:
        horizon = max(SERIES_HORIZON_DAYS, (series.start_date - today).days + 7)
        materialize_series(series, now, horizon)
        occurrence = (
            series.occurrences.filter(date__gte=today)
            .order_by('date', 'due_time', 'pk').first()
            or series.occurrences.order_by('-date', 'pk').first()
        )
    task = task_to_dict(occurrence, now, profile) if occurrence is not None else None
    return {
        'id': series.pk,
        'series_id': series.pk,
        'title': series.title,
        'time': series.due_time.strftime('%H:%M') if series.due_time else None,
        'is_all_day': series.due_time is None,
        'recurrence': series.recurrence,
        'recurrence_label': format_recurrence_label(series.recurrence),
        'start_date': series.start_date.isoformat(),
        'next_date': occurrence.date.isoformat() if occurrence is not None else None,
        'task': task,
    }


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
    elif new_status == Task.Status.MISSED:
        task.status = Task.Status.MISSED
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
    # Прошедшие вхождения повторяющихся планов закрываем и досоздаём будущие.
    expire_missed_series_tasks(now)
    ensure_series_materialized(now)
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
    series = task.series if task.series_id else None
    pack = series.pack if series and series.pack_id else None
    return {
        'id': task.pk,
        'title': task.title,
        'notes': task.notes,
        'date': task.date.isoformat(),
        'time': task.due_time.strftime('%H:%M') if task.due_time else None,
        'is_all_day': task.due_time is None,
        'priority': task.priority,
        'status': task.status,
        'series_id': series.pk if series else None,
        'recurrence': series.recurrence if series else 'none',
        'recurrence_label': format_recurrence_label(series.recurrence) if series else '',
        'series_start': series.start_date.isoformat() if series else None,
        'pack_id': pack.pk if pack else None,
        'pack_name': pack.name if pack else None,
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
