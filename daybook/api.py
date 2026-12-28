"""JSON API ежедневника."""
from __future__ import annotations

import json
import uuid
from datetime import date, datetime, time
from functools import wraps

from django.db.models import Max
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt

from . import push
from .models import NotificationLog, Profile, PushSubscription, Task, TaskPack, TaskSeries
from .services import (
    MAX_REMIND_BEFORE,
    MAX_REPEAT_INTERVAL,
    MIN_REMIND_BEFORE,
    MIN_REPEAT_INTERVAL,
    SNOOZE_MINUTES,
    apply_status,
    convert_task_to_series,
    create_pack,
    create_pack_item,
    create_series_task,
    delete_pack,
    delete_task,
    ensure_series_for_range,
    expire_missed_series_tasks,
    format_dt_label,
    get_profile,
    initial_schedule,
    log_to_dict,
    pack_item_to_dict,
    pack_to_dict,
    send_test_notification,
    snooze_task,
    standalone_series_to_dict,
    task_to_dict,
    update_pack,
    update_pack_item,
    update_series_occurrence,
)

PRIORITY_ORDER = {Task.Priority.HIGH: 0, Task.Priority.NORMAL: 1, Task.Priority.LOW: 2}
LIST_SCOPES = {'upcoming', 'overdue', 'done', 'all'}
PACK_ITEM_FIELDS = {'title', 'notes', 'time', 'priority', 'remind_before', 'repeat_interval'}


class ApiError(Exception):
    def __init__(self, message: str, status: int = 400, errors: dict | None = None):
        super().__init__(message)
        self.message = message
        self.status = status
        self.errors = errors or {}


def now_ms(now=None) -> int:
    return int((now or timezone.now()).timestamp() * 1000)


def ok(data: dict | None = None, status: int = 200, now=None) -> JsonResponse:
    body = {'ok': True}
    if data:
        body.update(data)
    body['now_ts'] = now_ms(now)
    response = JsonResponse(body, status=status)
    response['Cache-Control'] = 'no-store'
    return response


def fail(message: str, status: int = 400, errors: dict | None = None, now=None) -> JsonResponse:
    response = JsonResponse(
        {'ok': False, 'error': message, 'errors': errors or {}, 'now_ts': now_ms(now)},
        status=status,
    )
    response['Cache-Control'] = 'no-store'
    return response


def api_endpoint(*methods: str):
    """Проверяет авторизацию, метод и превращает ApiError в аккуратный JSON."""

    def decorator(view):
        @wraps(view)
        def wrapper(request, *args, **kwargs):
            if not request.user.is_authenticated:
                return fail('Требуется вход в аккаунт.', status=401)
            if request.method not in methods:
                return fail('Метод не поддерживается.', status=405)
            try:
                return view(request, *args, **kwargs)
            except ApiError as exc:
                return fail(exc.message, status=exc.status, errors=exc.errors)

        return wrapper

    return decorator


def parse_json(request) -> dict:
    if not request.body:
        return {}
    try:
        data = json.loads(request.body.decode('utf-8'))
    except (ValueError, UnicodeDecodeError):
        raise ApiError('Некорректный формат запроса.', status=400)
    if not isinstance(data, dict):
        raise ApiError('Ожидался JSON-объект.', status=400)
    return data


def parse_date_param(value, field: str = 'date') -> date:
    try:
        return date.fromisoformat(str(value).strip())
    except (ValueError, TypeError):
        raise ApiError('Некорректная дата.', status=400, errors={field: 'Укажите корректную дату.'})


def parse_time_value(value) -> time | None:
    if value in (None, ''):
        return None
    text = str(value).strip()
    for fmt in ('%H:%M', '%H:%M:%S'):
        try:
            return datetime.strptime(text, fmt).time()
        except ValueError:
            continue
    raise ValueError('bad time')


def validate_task_payload(data: dict, *, partial: bool, profile: Profile) -> dict:
    """Валидирует поля задачи. Возвращает словарь очищенных значений для модели."""
    errors: dict[str, str] = {}
    cleaned: dict = {}

    if not partial or 'title' in data:
        raw_title = data.get('title')
        title = raw_title.strip() if isinstance(raw_title, str) else ''
        if not title:
            errors['title'] = 'Введите название задачи.'
        elif len(title) > 200:
            errors['title'] = 'Название слишком длинное — до 200 символов.'
        else:
            cleaned['title'] = title

    if not partial or 'notes' in data:
        raw_notes = data.get('notes', '')
        if raw_notes is None:
            raw_notes = ''
        if not isinstance(raw_notes, str):
            errors['notes'] = 'Заметка должна быть текстом.'
        else:
            notes = raw_notes.strip()
            if len(notes) > 2000:
                errors['notes'] = 'Заметка слишком длинная — до 2000 символов.'
            else:
                cleaned['notes'] = notes

    if not partial or 'date' in data:
        raw_date = data.get('date')
        try:
            parsed_date = date.fromisoformat(str(raw_date).strip())
            if not (2000 <= parsed_date.year <= 2100):
                raise ValueError
            cleaned['date'] = parsed_date
        except (ValueError, TypeError):
            errors['date'] = 'Укажите корректную дату.'

    if not partial or 'time' in data:
        raw_time = data.get('time')
        try:
            cleaned['due_time'] = parse_time_value(raw_time)
        except ValueError:
            errors['time'] = 'Укажите время в формате ЧЧ:ММ.'

    if not partial or 'priority' in data:
        priority = data.get('priority', Task.Priority.NORMAL)
        if priority not in Task.Priority.values:
            errors['priority'] = 'Неизвестный приоритет.'
        else:
            cleaned['priority'] = priority

    if not partial or 'remind_before' in data:
        if 'remind_before' in data:
            raw_remind = data.get('remind_before')
        else:
            raw_remind = profile.default_remind_before
        try:
            if isinstance(raw_remind, bool):
                raise ValueError
            remind_before = int(raw_remind)
            if not (MIN_REMIND_BEFORE <= remind_before <= MAX_REMIND_BEFORE):
                raise ValueError
            cleaned['remind_before'] = remind_before
        except (ValueError, TypeError):
            errors['remind_before'] = 'Напоминание заранее — от 0 до 10080 минут (7 дней).'

    if not partial or 'repeat_interval' in data:
        if 'repeat_interval' in data:
            raw_repeat = data.get('repeat_interval')
        else:
            raw_repeat = profile.default_repeat_interval
        try:
            if isinstance(raw_repeat, bool):
                raise ValueError
            repeat_interval = int(raw_repeat)
            if not (MIN_REPEAT_INTERVAL <= repeat_interval <= MAX_REPEAT_INTERVAL):
                raise ValueError
            cleaned['repeat_interval'] = repeat_interval
        except (ValueError, TypeError):
            errors['repeat_interval'] = 'Интервал повтора — от 1 минуты до 24 часов.'

    if not partial or 'recurrence' in data:
        recurrence = data.get('recurrence', 'none')
        allowed = {'none', *TaskSeries.Recurrence.values}
        if recurrence not in allowed:
            errors['recurrence'] = 'Выберите вариант повторения из списка.'
        else:
            cleaned['recurrence'] = recurrence

    if errors:
        raise ApiError('Проверьте заполнение полей.', status=400, errors=errors)
    return cleaned


def validate_pack_payload(data: dict, *, partial: bool) -> dict:
    """Валидирует название, повторение и первый день пачки."""
    errors: dict[str, str] = {}
    cleaned: dict = {}

    if not partial or 'name' in data:
        raw_name = data.get('name')
        name = raw_name.strip() if isinstance(raw_name, str) else ''
        if not name:
            errors['name'] = 'Введите название пачки.'
        elif len(name) > 120:
            errors['name'] = 'Название слишком длинное — до 120 символов.'
        else:
            cleaned['name'] = name

    if not partial or 'recurrence' in data:
        recurrence = data.get('recurrence', TaskSeries.Recurrence.DAILY)
        if recurrence not in TaskSeries.Recurrence.values:
            errors['recurrence'] = 'Выберите вариант повторения из списка (каждый день, по будням, каждую неделю или каждый месяц).'
        else:
            cleaned['recurrence'] = recurrence

    if not partial or 'start_date' in data:
        raw_date = data.get('start_date')
        try:
            parsed_date = date.fromisoformat(str(raw_date).strip())
            if not (2000 <= parsed_date.year <= 2100):
                raise ValueError
            cleaned['start_date'] = parsed_date
        except (ValueError, TypeError):
            errors['start_date'] = 'Укажите корректную дату.'

    if errors:
        raise ApiError('Проверьте заполнение полей.', status=400, errors=errors)
    return cleaned


def validate_pack_item_payload(data: dict, *, partial: bool, profile: Profile) -> dict:
    """Валидирует поля задания пачки.

    Повторение и первый день у задания не свои — они общие у пачки,
    поэтому эти ключи игнорируются. Остальные поля проверяются как у задачи.
    """
    sanitized = {key: value for key, value in data.items() if key in PACK_ITEM_FIELDS}
    if not partial:
        sanitized.setdefault('date', '2000-01-01')
        sanitized.setdefault('recurrence', TaskSeries.Recurrence.DAILY)
    cleaned = validate_task_payload(sanitized, partial=partial, profile=profile)
    cleaned.pop('date', None)
    cleaned.pop('recurrence', None)
    return cleaned


def sort_tasks_for_range(tasks: list[Task]):
    """Сортировка внутри дня: сначала задачи со временем, затем «на весь день»."""
    return sorted(
        tasks,
        key=lambda t: (
            t.date,
            t.due_time is None,
            t.due_time or time.min,
            PRIORITY_ORDER.get(t.priority, 1),
            t.created_at,
            t.pk,
        ),
    )


def collapse_series_occurrences(items: list[dict], today_iso: str) -> list[dict]:
    """В общем списке оставляет у повторяющихся планов только ближайшее будущее вхождение.

    История (выполненные и пропущенные) сохраняется целиком, а вместо череды
    одинаковых будущих задач показывается одна — ближайшая.
    """
    kept: list[dict] = []
    nearest: dict[int, dict] = {}
    for item in items:
        series_id = item.get('series_id')
        if not series_id:
            kept.append(item)
            continue
        if item['status'] == Task.Status.DONE or item['date'] < today_iso:
            kept.append(item)
            continue
        key = (item['date'], item['time'] or '', item['id'])
        current = nearest.get(series_id)
        if current is None or key < (current['date'], current['time'] or '', current['id']):
            nearest[series_id] = item
    kept.extend(nearest.values())
    kept.sort(key=lambda t: (t['date'], t['time'] is None, t['time'] or '', t['id']))
    return kept


# ---------------------------------------------------------------------------
# Задачи
# ---------------------------------------------------------------------------

@api_endpoint('GET', 'POST')
def tasks_view(request):
    profile = get_profile(request.user)
    now = timezone.now()

    if request.method == 'GET':
        start_raw = request.GET.get('start')
        end_raw = request.GET.get('end')
        if start_raw or end_raw:
            start = parse_date_param(start_raw or end_raw, 'start')
            end = parse_date_param(end_raw or start_raw, 'end')
            if end < start:
                raise ApiError('Конец диапазона раньше начала.', status=400)
            if (end - start).days > 800:
                raise ApiError('Слишком большой диапазон дат.', status=400)
            expire_missed_series_tasks(now)
            ensure_series_for_range(request.user, end, now)
            tasks = list(
                Task.objects.filter(user=request.user, date__gte=start, date__lte=end)
                .select_related('series', 'series__pack')
            )
            tasks = sort_tasks_for_range(tasks)
            return ok(
                {
                    'tasks': [task_to_dict(t, now, profile) for t in tasks],
                    'range': {'start': start.isoformat(), 'end': end.isoformat()},
                },
                now=now,
            )

        scope = request.GET.get('scope', 'upcoming')
        if scope not in LIST_SCOPES:
            raise ApiError('Неизвестный фильтр.', status=400)
        query = (request.GET.get('q') or '').strip()
        query_lower = query.lower()
        expire_missed_series_tasks(now)
        all_tasks = list(Task.objects.filter(user=request.user).select_related('series', 'series__pack'))
        serialized = [task_to_dict(t, now, profile) for t in all_tasks]
        serialized = collapse_series_occurrences(serialized, timezone.localdate(now).isoformat())

        counts = {
            'upcoming': sum(1 for t in serialized if t['status'] != Task.Status.DONE and t['due_ts'] >= now_ms(now)),
            'overdue': sum(1 for t in serialized if t['overdue']),
            'done': sum(1 for t in serialized if t['status'] == Task.Status.DONE),
            'all': len(serialized),
        }

        if query_lower:
            serialized = [
                t for t in serialized
                if query_lower in t['title'].lower() or query_lower in t['notes'].lower()
            ]

        if scope == 'upcoming':
            items = [t for t in serialized if t['status'] != Task.Status.DONE and t['due_ts'] >= now_ms(now)]
            items.sort(key=lambda t: (t['due_ts'], PRIORITY_ORDER.get(t['priority'], 1), t['id']))
        elif scope == 'overdue':
            items = [t for t in serialized if t['overdue']]
            items.sort(key=lambda t: (t['due_ts'], t['id']))
        elif scope == 'done':
            items = [t for t in serialized if t['status'] == Task.Status.DONE]
            items.sort(key=lambda t: (t['completed_at'] or '', t['id']), reverse=True)
        else:
            items = serialized
            items.sort(key=lambda t: (t['date'], t['time'] is None, t['time'] or '', t['id']), reverse=True)

        return ok({'tasks': items, 'scope': scope, 'query': query, 'counts': counts}, now=now)

    # POST /api/tasks/
    data = parse_json(request)
    cleaned = validate_task_payload(data, partial=False, profile=profile)
    recurrence = cleaned.pop('recurrence', 'none')
    if recurrence != 'none':
        _series, task = create_series_task(request.user, cleaned, recurrence, now)
    else:
        task = Task(user=request.user, status=Task.Status.PLANNED, **cleaned)
        initial_schedule(task, now)
        task.save()
    task_payload = task_to_dict(task, now, profile) if task is not None else None
    return ok({'task': task_payload}, status=201, now=now)


@api_endpoint('PATCH', 'DELETE')
def task_detail_view(request, pk: int):
    task = Task.objects.filter(pk=pk, user=request.user).select_related('series__pack').first()
    if task is None:
        raise ApiError('Задача не найдена.', status=404)
    profile = get_profile(request.user)
    now = timezone.now()

    if request.method == 'DELETE':
        scope = request.GET.get('scope', 'single')
        had_series = scope == 'series' and task.series_id is not None
        count = delete_task(task, scope)
        return ok(
            {'deleted': pk, 'deleted_series': had_series, 'deleted_count': count},
            now=now,
        )

    data = parse_json(request)
    cleaned = validate_task_payload(data, partial=True, profile=profile)
    recurrence_in = cleaned.get('recurrence')

    if task.series_id:
        result, rescheduled = update_series_occurrence(task, cleaned, now)
        return ok(
            {
                'task': task_to_dict(result, now, profile) if result is not None else None,
                'rescheduled': rescheduled,
            },
            now=now,
        )

    if recurrence_in and recurrence_in != 'none':
        task, rescheduled = convert_task_to_series(task, cleaned, recurrence_in, now)
        return ok({'task': task_to_dict(task, now, profile), 'rescheduled': rescheduled}, now=now)

    cleaned.pop('recurrence', None)
    timing_fields = {'date', 'due_time', 'remind_before', 'repeat_interval'}
    reschedule = False
    for field, value in cleaned.items():
        if field in timing_fields and getattr(task, field) != value:
            reschedule = True
        setattr(task, field, value)
    if task.status == Task.Status.PLANNED and reschedule:
        initial_schedule(task, now)
    task.save()
    return ok({'task': task_to_dict(task, now, profile), 'rescheduled': reschedule}, now=now)


@api_endpoint('POST')
def task_status_view(request, pk: int):
    task = Task.objects.filter(pk=pk, user=request.user).select_related('series__pack').first()
    if task is None:
        raise ApiError('Задача не найдена.', status=404)
    data = parse_json(request)
    new_status = data.get('status')
    if new_status not in Task.Status.values:
        raise ApiError('Неизвестный статус задачи.', status=400)
    now = timezone.now()
    apply_status(task, new_status, now)
    profile = get_profile(request.user)
    return ok({'task': task_to_dict(task, now, profile)}, now=now)


@api_endpoint('POST')
def task_snooze_view(request, pk: int):
    task = Task.objects.filter(pk=pk, user=request.user).select_related('series__pack').first()
    if task is None:
        raise ApiError('Задача не найдена.', status=404)
    data = parse_json(request)
    minutes = data.get('minutes', SNOOZE_MINUTES)
    try:
        if isinstance(minutes, bool):
            raise ValueError
        minutes = int(minutes)
        if not (1 <= minutes <= 1440):
            raise ValueError
    except (ValueError, TypeError):
        raise ApiError('Некорректный интервал отложенного напоминания.', status=400)
    if task.status != Task.Status.PLANNED:
        raise ApiError('Отложить можно только запланированную задачу.', status=400)
    now = timezone.now()
    snooze_task(task, minutes, now)
    profile = get_profile(request.user)
    payload = task_to_dict(task, now, profile)
    payload['snoozed_minutes'] = minutes
    return ok({'task': payload}, now=now)


# ---------------------------------------------------------------------------
# Пачки дел
# ---------------------------------------------------------------------------

@api_endpoint('GET', 'POST')
def packs_view(request):
    profile = get_profile(request.user)
    now = timezone.now()

    if request.method == 'GET':
        packs = list(TaskPack.objects.filter(user=request.user))
        standalone = list(
            TaskSeries.objects.filter(user=request.user, pack__isnull=True)
            .select_related('user')
            .order_by('created_at', 'pk')
        )
        return ok(
            {
                'packs': [pack_to_dict(pack, now) for pack in packs],
                'standalone': [standalone_series_to_dict(series, now, profile) for series in standalone],
            },
            now=now,
        )

    data = parse_json(request)
    cleaned = validate_pack_payload(data, partial=False)
    pack = create_pack(
        request.user, cleaned['name'], cleaned['recurrence'], cleaned['start_date'], now
    )
    return ok({'pack': pack_to_dict(pack, now)}, status=201, now=now)


@api_endpoint('GET', 'PATCH', 'DELETE')
def pack_detail_view(request, pk: int):
    pack = TaskPack.objects.filter(pk=pk, user=request.user).first()
    if pack is None:
        raise ApiError('Пачка не найдена.', status=404)
    now = timezone.now()

    if request.method == 'GET':
        return ok({'pack': pack_to_dict(pack, now)}, now=now)

    if request.method == 'DELETE':
        series_count = pack.series.count()
        count = delete_pack(pack)
        return ok(
            {'deleted': pk, 'deleted_series': series_count, 'deleted_count': count},
            now=now,
        )

    data = parse_json(request)
    cleaned = validate_pack_payload(data, partial=True)
    pack, rescheduled = update_pack(
        pack,
        name=cleaned.get('name'),
        recurrence=cleaned.get('recurrence'),
        start_date=cleaned.get('start_date'),
        now=now,
    )
    return ok({'pack': pack_to_dict(pack, now), 'rescheduled': rescheduled}, now=now)


@api_endpoint('POST')
def pack_items_view(request, pk: int):
    pack = TaskPack.objects.filter(pk=pk, user=request.user).first()
    if pack is None:
        raise ApiError('Пачка не найдена.', status=404)
    profile = get_profile(request.user)
    now = timezone.now()
    data = parse_json(request)
    cleaned = validate_pack_item_payload(data, partial=False, profile=profile)
    series = create_pack_item(pack, cleaned, now)
    item = pack_item_to_dict(series, now)
    pack_data = pack_to_dict(pack, now)
    # В ответе отдаём задание из свежей пачки — с ближайшей датой повтора.
    item = next((i for i in pack_data['items'] if i['id'] == series.pk), item)
    return ok({'item': item, 'pack': pack_data}, status=201, now=now)


@api_endpoint('PATCH', 'DELETE')
def pack_item_detail_view(request, pk: int):
    series = TaskSeries.objects.filter(pk=pk, user=request.user, pack__isnull=False).first()
    if series is None:
        raise ApiError('Задание пачки не найдено.', status=404)
    profile = get_profile(request.user)
    now = timezone.now()
    pack = series.pack

    if request.method == 'DELETE':
        series.delete()
        return ok({'deleted': pk, 'pack': pack_to_dict(pack, now)}, now=now)

    data = parse_json(request)
    cleaned = validate_pack_item_payload(data, partial=True, profile=profile)
    series, rescheduled = update_pack_item(series, cleaned, now)
    pack_data = pack_to_dict(pack, now)
    item = next((i for i in pack_data['items'] if i['id'] == series.pk), pack_item_to_dict(series, now))
    return ok(
        {
            'item': item,
            'pack': pack_data,
            'rescheduled': rescheduled,
        },
        now=now,
    )


# ---------------------------------------------------------------------------
# Push-подписки
# ---------------------------------------------------------------------------

@api_endpoint('GET')
def push_key_view(request):
    public_key = push.get_public_key()
    return ok({'public_key': public_key, 'supported': bool(public_key)})


@api_endpoint('POST')
def push_subscribe_view(request):
    data = parse_json(request)
    subscription = data.get('subscription') if isinstance(data.get('subscription'), dict) else data
    endpoint = subscription.get('endpoint')
    keys = subscription.get('keys') or {}
    p256dh = keys.get('p256dh')
    auth = keys.get('auth')
    if not isinstance(endpoint, str) or not endpoint.startswith(('https://', 'http://localhost', 'http://127.0.0.1')):
        raise ApiError('Некорректный push-endpoint.', status=400)
    if not isinstance(p256dh, str) or not isinstance(auth, str) or not p256dh or not auth:
        raise ApiError('В подписке отсутствуют ключи шифрования.', status=400)
    if len(endpoint) > 2000:
        raise ApiError('Слишком длинный push-endpoint.', status=400)

    user_agent = str(data.get('user_agent') or request.META.get('HTTP_USER_AGENT') or '')[:300]
    PushSubscription.objects.update_or_create(
        endpoint=endpoint,
        defaults={
            'user': request.user,
            'p256dh': p256dh[:255],
            'auth': auth[:255],
            'user_agent': user_agent,
            'active': True,
            'failure_count': 0,
        },
    )
    total = PushSubscription.objects.filter(user=request.user, active=True).count()
    return ok({'subscribed': True, 'subscriptions': total})


@api_endpoint('POST')
def push_unsubscribe_view(request):
    data = parse_json(request)
    endpoint = data.get('endpoint')
    qs = PushSubscription.objects.filter(user=request.user)
    if isinstance(endpoint, str) and endpoint:
        qs = qs.filter(endpoint=endpoint)
    deleted, _ = qs.delete()
    total = PushSubscription.objects.filter(user=request.user, active=True).count()
    return ok({'unsubscribed': True, 'deleted': deleted, 'subscriptions': total})


@api_endpoint('POST')
def push_test_view(request):
    log, total, delivered = send_test_notification(request.user)
    return ok({
        'delivered': delivered > 0,
        'total': total,
        'delivered_count': delivered,
        'log': log_to_dict(log),
    })


# ---------------------------------------------------------------------------
# Лента уведомлений (резерв для локальных уведомлений и live-обновлений)
# ---------------------------------------------------------------------------

@api_endpoint('GET')
def feed_view(request):
    try:
        after = int(request.GET.get('after', '0'))
    except ValueError:
        after = 0
    logs_qs = NotificationLog.objects.filter(user=request.user).exclude(kind=NotificationLog.Kind.TEST)
    latest_id = logs_qs.aggregate(m=Max('id'))['m'] or 0
    logs = list(logs_qs.select_related('task').filter(id__gt=max(0, after)).order_by('id')[:50])
    return ok({
        'logs': [log_to_dict(log) for log in logs],
        'latest_id': latest_id,
    })


# ---------------------------------------------------------------------------
# Действия из push-уведомлений (service worker) — без CSRF, но по action_token
# ---------------------------------------------------------------------------

@csrf_exempt
def push_action_view(request):
    if request.method != 'POST':
        return fail('Метод не поддерживается.', status=405)
    try:
        data = parse_json(request)
    except ApiError as exc:
        return fail(exc.message, status=exc.status)

    token_raw = data.get('token')
    action = data.get('action')
    task_id = data.get('task_id')
    if action not in {'start', 'done', 'snooze'}:
        return fail('Неизвестное действие.', status=400)
    try:
        token = uuid.UUID(str(token_raw))
    except (ValueError, TypeError, AttributeError):
        return fail('Недействительный токен действия.', status=403)
    profile = Profile.objects.select_related('user').filter(action_token=token).first()
    if profile is None:
        return fail('Недействительный токен действия.', status=403)
    try:
        task_id = int(task_id)
    except (ValueError, TypeError):
        return fail('Некорректная задача.', status=400)
    task = Task.objects.filter(pk=task_id, user=profile.user).select_related('series__pack').first()
    if task is None:
        return fail('Задача не найдена.', status=404)

    now = timezone.now()
    message = ''
    if action == 'start':
        if task.status == Task.Status.PLANNED:
            apply_status(task, Task.Status.IN_PROGRESS, now)
            message = 'Задача взята в работу — напоминания остановлены.'
        elif task.status == Task.Status.IN_PROGRESS:
            message = 'Задача уже в работе.'
        else:
            message = 'Задача уже выполнена.'
    elif action == 'done':
        if task.status != Task.Status.DONE:
            apply_status(task, Task.Status.DONE, now)
            message = 'Отлично! Задача выполнена.'
        else:
            message = 'Задача уже выполнена.'
    else:  # snooze
        if task.status != Task.Status.PLANNED:
            return fail('Эту задачу уже нельзя отложить.', status=409)
        snooze_task(task, SNOOZE_MINUTES, now)
        message = f'Напомним снова через {SNOOZE_MINUTES} минут.'

    return ok({
        'task': task_to_dict(task, now, profile),
        'message': message,
        'snoozed_until': format_dt_label(task.next_notify_at, now) if task.next_notify_at else None,
    }, now=now)
