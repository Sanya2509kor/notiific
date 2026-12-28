"""Тесты «Мой день» (Notific): планировщик напоминаний, API, push, страницы и формы."""
from __future__ import annotations

import json
import tempfile
from datetime import date, datetime, time, timedelta
from pathlib import Path
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from . import push, services
from .models import NotificationLog, Profile, PushSubscription, Task, TaskPack, TaskSeries

User = get_user_model()

PUSH_OK = (True, 201, None)


def make_user(username: str = 'anna', password: str = 'StrongPass123', **extra) -> User:
    return User.objects.create_user(username=username, password=password, **extra)


def make_subscription(user, endpoint: str = 'https://push.example.com/send/abc') -> PushSubscription:
    return PushSubscription.objects.create(
        user=user,
        endpoint=endpoint,
        p256dh='BOrA1p256dhKeyExampleLongEnoughStringForTests000000000000000000000000000000000000000000',
        auth='authSecretExample123',
    )


class ApiTestCase(TestCase):
    """Общая обвязка для тестов JSON API."""

    def setUp(self):
        self.user = make_user()
        self.other = make_user('boris')
        self.profile = services.get_profile(self.user)
        self.client = Client()
        self.client.force_login(self.user)

    def post_json(self, url: str, payload: dict, client: Client | None = None):
        return (client or self.client).post(
            url, data=json.dumps(payload), content_type='application/json'
        )

    def patch_json(self, url: str, payload: dict, client: Client | None = None):
        return (client or self.client).patch(
            url, data=json.dumps(payload), content_type='application/json'
        )

    def create_task(self, **kwargs) -> Task:
        now = timezone.now()
        defaults = {
            'user': self.user,
            'title': 'Позвонить родителям',
            'date': timezone.localdate(),
            'due_time': (now + timedelta(hours=2)).time().replace(second=0, microsecond=0),
            'remind_before': 15,
            'repeat_interval': 10,
        }
        defaults.update(kwargs)
        return Task.objects.create(**defaults)


# ===========================================================================
# Форматирование
# ===========================================================================

class FormattingTests(TestCase):
    def test_plural_ru(self):
        self.assertEqual(services.plural_ru(1, 'минуту', 'минуты', 'минут'), 'минуту')
        self.assertEqual(services.plural_ru(2, 'минуту', 'минуты', 'минут'), 'минуты')
        self.assertEqual(services.plural_ru(5, 'минуту', 'минуты', 'минут'), 'минут')
        self.assertEqual(services.plural_ru(11, 'минуту', 'минуты', 'минут'), 'минут')
        self.assertEqual(services.plural_ru(21, 'минуту', 'минуты', 'минут'), 'минуту')
        self.assertEqual(services.plural_ru(0, 'минуту', 'минуты', 'минут'), 'минут')

    def test_remind_labels(self):
        self.assertEqual(services.format_remind_label(0), 'Вовремя')
        self.assertEqual(services.format_remind_label(5), 'За 5 минут')
        self.assertEqual(services.format_remind_label(15), 'За 15 минут')
        self.assertEqual(services.format_remind_label(60), 'За 1 час')
        self.assertEqual(services.format_remind_label(120), 'За 2 часа')
        self.assertEqual(services.format_remind_label(1440), 'За 1 день')
        self.assertEqual(services.format_remind_label(2880), 'За 2 дня')

    def test_repeat_labels(self):
        self.assertEqual(services.format_repeat_label(5), 'Каждые 5 минут')
        self.assertEqual(services.format_repeat_label(10), 'Каждые 10 минут')
        self.assertEqual(services.format_repeat_label(15), 'Каждые 15 минут')
        self.assertEqual(services.format_repeat_label(60), 'Каждый час')
        self.assertEqual(services.format_repeat_label(120), 'Каждые 2 часа')
        self.assertEqual(services.format_repeat_label(1440), 'Каждый день')

    def test_dt_label(self):
        tz = timezone.get_current_timezone()
        now = datetime(2026, 12, 27, 12, 0, tzinfo=tz)
        self.assertEqual(services.format_dt_label(now, now), 'сегодня в 12:00')
        self.assertEqual(
            services.format_dt_label(datetime(2026, 12, 28, 9, 5, tzinfo=tz), now),
            'завтра в 09:05',
        )
        self.assertEqual(
            services.format_dt_label(datetime(2026, 12, 26, 18, 30, tzinfo=tz), now),
            'вчера в 18:30',
        )
        self.assertEqual(
            services.format_dt_label(datetime(2027, 1, 3, 8, 0, tzinfo=tz), now),
            '3 января 2027 в 08:00',
        )
        self.assertEqual(services.format_dt_label(None, now), '')


# ===========================================================================
# Планировщик: initial_schedule, повторы, тихие часы, статусы
# ===========================================================================

class InitialScheduleTests(TestCase):
    def setUp(self):
        self.user = make_user()
        self.profile = services.get_profile(self.user)
        self.tz = timezone.get_current_timezone()
        self.now = datetime(2026, 12, 27, 10, 0, tzinfo=self.tz)

    def _task(self, **kwargs):
        defaults = {
            'user': self.user,
            'title': 'Задача',
            'date': date(2026, 12, 27),
            'due_time': time(12, 0),
            'remind_before': 15,
            'repeat_interval': 10,
        }
        defaults.update(kwargs)
        return Task(**defaults)

    def test_advance_in_future(self):
        task = self._task()
        services.initial_schedule(task, self.now)
        self.assertEqual(task.notify_stage, Task.Stage.ADVANCE)
        self.assertEqual(task.next_notify_at, datetime(2026, 12, 27, 11, 45, tzinfo=self.tz))

    def test_advance_passed_due_in_future(self):
        task = self._task(due_time=time(10, 10))
        services.initial_schedule(task, self.now)
        self.assertEqual(task.notify_stage, Task.Stage.DUE)
        self.assertEqual(task.next_notify_at, datetime(2026, 12, 27, 10, 10, tzinfo=self.tz))

    def test_overdue_reminds_immediately(self):
        task = self._task(due_time=time(9, 0))
        services.initial_schedule(task, self.now)
        self.assertEqual(task.notify_stage, Task.Stage.REPEAT)
        self.assertEqual(task.next_notify_at, self.now)

    def test_remind_zero_goes_straight_to_due(self):
        task = self._task(remind_before=0)
        services.initial_schedule(task, self.now)
        self.assertEqual(task.notify_stage, Task.Stage.DUE)
        self.assertEqual(task.next_notify_at, datetime(2026, 12, 27, 12, 0, tzinfo=self.tz))

    def test_all_day_uses_profile_time(self):
        self.profile.all_day_time = time(9, 30)
        self.profile.save()
        task = self._task(due_time=None, remind_before=0)
        early = datetime(2026, 12, 27, 8, 0, tzinfo=self.tz)
        services.initial_schedule(task, early)
        self.assertEqual(task.next_notify_at, datetime(2026, 12, 27, 9, 30, tzinfo=self.tz))
        self.assertEqual(task.notify_stage, Task.Stage.DUE)
        # Если время «на весь день» уже прошло — напоминаем сразу
        services.initial_schedule(task, self.now)
        self.assertEqual(task.next_notify_at, self.now)
        self.assertEqual(task.notify_stage, Task.Stage.REPEAT)

    def test_non_planned_task_not_scheduled(self):
        task = self._task(status=Task.Status.IN_PROGRESS)
        services.initial_schedule(task, self.now)
        self.assertIsNone(task.next_notify_at)


class QuietHoursTests(TestCase):
    def setUp(self):
        self.user = make_user()
        self.profile = services.get_profile(self.user)
        self.profile.quiet_hours_enabled = True
        self.profile.quiet_start = time(23, 0)
        self.profile.quiet_end = time(8, 0)
        self.profile.save()
        self.tz = timezone.get_current_timezone()

    def test_night_repeat_moves_to_morning(self):
        late = datetime(2026, 12, 27, 23, 30, tzinfo=self.tz)
        result = services.adjust_for_quiet_hours(late, self.profile)
        self.assertEqual(result, datetime(2026, 12, 28, 8, 0, tzinfo=self.tz))

    def test_after_midnight_moves_to_same_morning(self):
        night = datetime(2026, 12, 28, 3, 15, tzinfo=self.tz)
        result = services.adjust_for_quiet_hours(night, self.profile)
        self.assertEqual(result, datetime(2026, 12, 28, 8, 0, tzinfo=self.tz))

    def test_daytime_not_changed(self):
        day = datetime(2026, 12, 27, 14, 0, tzinfo=self.tz)
        self.assertEqual(services.adjust_for_quiet_hours(day, self.profile), day)

    def test_exact_end_not_changed(self):
        morning = datetime(2026, 12, 28, 8, 0, tzinfo=self.tz)
        self.assertEqual(services.adjust_for_quiet_hours(morning, self.profile), morning)

    def test_disabled_quiet_hours(self):
        self.profile.quiet_hours_enabled = False
        self.profile.save()
        late = datetime(2026, 12, 27, 23, 30, tzinfo=self.tz)
        self.assertEqual(services.adjust_for_quiet_hours(late, self.profile), late)

    def test_same_start_end_means_disabled(self):
        self.profile.quiet_start = time(23, 0)
        self.profile.quiet_end = time(23, 0)
        self.profile.save()
        late = datetime(2026, 12, 27, 23, 30, tzinfo=self.tz)
        self.assertEqual(services.adjust_for_quiet_hours(late, self.profile), late)

    def test_daytime_window(self):
        self.profile.quiet_start = time(13, 0)
        self.profile.quiet_end = time(15, 0)
        self.profile.save()
        inside = datetime(2026, 12, 27, 14, 0, tzinfo=self.tz)
        outside = datetime(2026, 12, 27, 16, 0, tzinfo=self.tz)
        self.assertEqual(
            services.adjust_for_quiet_hours(inside, self.profile),
            datetime(2026, 12, 27, 15, 0, tzinfo=self.tz),
        )
        self.assertEqual(services.adjust_for_quiet_hours(outside, self.profile), outside)


class NextAfterFireTests(TestCase):
    def setUp(self):
        self.user = make_user()
        self.profile = services.get_profile(self.user)
        self.profile.quiet_hours_enabled = False
        self.profile.save()
        self.tz = timezone.get_current_timezone()

    def _task(self, **kwargs):
        defaults = {
            'user': self.user,
            'title': 'Задача',
            'date': date(2026, 12, 27),
            'due_time': time(12, 0),
            'remind_before': 15,
            'repeat_interval': 10,
        }
        defaults.update(kwargs)
        return Task(**defaults)

    def test_advance_then_due(self):
        task = self._task()
        now = datetime(2026, 12, 27, 11, 45, tzinfo=self.tz)
        stage, nxt = services.next_after_fire(task, Task.Stage.ADVANCE, now, self.profile)
        self.assertEqual(stage, Task.Stage.DUE)
        self.assertEqual(nxt, datetime(2026, 12, 27, 12, 0, tzinfo=self.tz))

    def test_due_then_repeat_from_now(self):
        task = self._task()
        now = datetime(2026, 12, 27, 12, 0, tzinfo=self.tz)
        stage, nxt = services.next_after_fire(task, Task.Stage.DUE, now, self.profile)
        self.assertEqual(stage, Task.Stage.REPEAT)
        self.assertEqual(nxt, now + timedelta(minutes=10))

    def test_repeat_every_interval(self):
        task = self._task(repeat_interval=25)
        now = datetime(2026, 12, 27, 12, 40, tzinfo=self.tz)
        stage, nxt = services.next_after_fire(task, Task.Stage.REPEAT, now, self.profile)
        self.assertEqual(stage, Task.Stage.REPEAT)
        self.assertEqual(nxt, now + timedelta(minutes=25))

    def test_repeat_interval_minimum_one_minute(self):
        task = self._task(repeat_interval=0)
        now = datetime(2026, 12, 27, 12, 0, tzinfo=self.tz)
        _, nxt = services.next_after_fire(task, Task.Stage.REPEAT, now, self.profile)
        self.assertEqual(nxt, now + timedelta(minutes=1))

    def test_snooze_before_due_goes_to_due(self):
        task = self._task()
        now = datetime(2026, 12, 27, 11, 0, tzinfo=self.tz)
        stage, nxt = services.next_after_fire(task, Task.Stage.SNOOZED, now, self.profile)
        self.assertEqual(stage, Task.Stage.DUE)
        self.assertEqual(nxt, datetime(2026, 12, 27, 12, 0, tzinfo=self.tz))

    def test_snooze_after_due_goes_to_repeat(self):
        task = self._task()
        now = datetime(2026, 12, 27, 12, 30, tzinfo=self.tz)
        stage, nxt = services.next_after_fire(task, Task.Stage.SNOOZED, now, self.profile)
        self.assertEqual(stage, Task.Stage.REPEAT)
        self.assertEqual(nxt, now + timedelta(minutes=10))


class ApplyStatusTests(TestCase):
    def setUp(self):
        self.user = make_user()
        self.tz = timezone.get_current_timezone()
        self.now = datetime(2026, 12, 27, 10, 0, tzinfo=self.tz)

    def _task(self, status=Task.Status.PLANNED):
        return Task.objects.create(
            user=self.user,
            title='Задача',
            date=date(2026, 12, 27),
            due_time=time(12, 0),
            status=status,
            next_notify_at=self.now,
            notify_stage=Task.Stage.REPEAT,
        )

    def test_start_stops_reminders(self):
        task = self._task()
        services.apply_status(task, Task.Status.IN_PROGRESS, self.now)
        task.refresh_from_db()
        self.assertEqual(task.status, Task.Status.IN_PROGRESS)
        self.assertEqual(task.started_at, self.now)
        self.assertIsNone(task.next_notify_at)
        self.assertIsNone(task.completed_at)

    def test_done_sets_completed(self):
        task = self._task(Task.Status.IN_PROGRESS)
        services.apply_status(task, Task.Status.DONE, self.now)
        task.refresh_from_db()
        self.assertEqual(task.status, Task.Status.DONE)
        self.assertEqual(task.completed_at, self.now)
        self.assertIsNone(task.next_notify_at)

    def test_done_keeps_started_at(self):
        task = self._task(Task.Status.IN_PROGRESS)
        earlier = self.now - timedelta(minutes=5)
        task.started_at = earlier
        task.save()
        services.apply_status(task, Task.Status.DONE, self.now)
        task.refresh_from_db()
        self.assertEqual(task.started_at, earlier)

    def test_back_to_planned_reschedules(self):
        task = self._task(Task.Status.DONE)
        task.started_at = self.now
        task.completed_at = self.now
        task.save()
        services.apply_status(task, Task.Status.PLANNED, self.now)
        task.refresh_from_db()
        self.assertEqual(task.status, Task.Status.PLANNED)
        self.assertIsNone(task.started_at)
        self.assertIsNone(task.completed_at)
        # 10:00, срок 12:00, заранее 15 минут → сначала уведомление в 11:45
        self.assertEqual(task.notify_stage, Task.Stage.ADVANCE)
        self.assertEqual(task.next_notify_at, datetime(2026, 12, 27, 11, 45, tzinfo=self.tz))

    def test_invalid_status(self):
        task = self._task()
        with self.assertRaises(ValueError):
            services.apply_status(task, 'archived', self.now)

    def test_snooze_only_for_planned(self):
        task = self._task(Task.Status.IN_PROGRESS)
        with self.assertRaises(ValueError):
            services.snooze_task(task, 10, self.now)

    def test_snooze_sets_next_time(self):
        task = self._task()
        services.snooze_task(task, 10, self.now)
        task.refresh_from_db()
        self.assertEqual(task.notify_stage, Task.Stage.SNOOZED)
        self.assertEqual(task.next_notify_at, self.now + timedelta(minutes=10))


class NotificationTextTests(TestCase):
    def setUp(self):
        self.user = make_user()
        self.profile = services.get_profile(self.user)
        self.tz = timezone.get_current_timezone()
        self.now = datetime(2026, 12, 27, 11, 45, tzinfo=self.tz)

    def _task(self, **kwargs):
        defaults = {
            'user': self.user,
            'title': 'Созвон с командой',
            'date': date(2026, 12, 27),
            'due_time': time(12, 0),
            'remind_before': 15,
            'repeat_interval': 10,
        }
        defaults.update(kwargs)
        return Task(**defaults)

    def test_advance_text(self):
        title, body = services.compose_notification(self._task(), Task.Stage.ADVANCE, self.now, self.profile)
        self.assertEqual(title, 'Через 15 минут: Созвон с командой')
        self.assertEqual(body, 'Начало в 12:00.')

    def test_advance_far_ahead_text(self):
        task = self._task(remind_before=1440)
        now = datetime(2026, 12, 26, 12, 0, tzinfo=self.tz)
        title, body = services.compose_notification(task, Task.Stage.ADVANCE, now, self.profile)
        self.assertEqual(title, 'Скоро по плану: Созвон с командой')
        self.assertEqual(body, 'Начало в 12:00.')

    def test_due_text_with_notes(self):
        task = self._task(notes='Обсудить сроки и бюджет')
        title, body = services.compose_notification(task, Task.Stage.DUE, self.now, self.profile)
        self.assertEqual(title, 'Пора выполнять: Созвон с командой')
        self.assertIn('Начало в 12:00.', body)
        self.assertIn('Обсудить сроки и бюджет', body)

    def test_due_text_without_notes(self):
        title, body = services.compose_notification(self._task(), Task.Stage.DUE, self.now, self.profile)
        self.assertIn('Нажмите «Начинаю»', body)

    def test_repeat_text(self):
        title, body = services.compose_notification(self._task(), Task.Stage.REPEAT, self.now, self.profile)
        self.assertEqual(title, 'Вы ещё не начали: Созвон с командой')
        self.assertIn('По плану в 12:00.', body)

    def test_all_day_texts(self):
        task = self._task(due_time=None)
        _, body = services.compose_notification(task, Task.Stage.DUE, self.now, self.profile)
        self.assertIn('Задача на весь день.', body)
        title, body = services.compose_notification(task, Task.Stage.REPEAT, self.now, self.profile)
        self.assertIn('Задача на весь день.', body)
        self.assertTrue(title.startswith('Вы ещё не начали'))

    def test_snoozed_text_before_due(self):
        title, body = services.compose_notification(self._task(), Task.Stage.SNOOZED, self.now, self.profile)
        self.assertEqual(title, 'Напоминание: Созвон с командой')
        self.assertIn('Начало в 12:00.', body)

    def test_notes_are_truncated(self):
        task = self._task(notes='а' * 300)
        after_due = datetime(2026, 12, 27, 12, 30, tzinfo=self.tz)
        _, body = services.compose_notification(task, Task.Stage.SNOOZED, after_due, self.profile)
        self.assertEqual(len(body), 110)
        self.assertTrue(body.endswith('…'))
        self.assertEqual(body[:109], 'а' * 109)

    def test_notes_whitespace_collapsed(self):
        task = self._task(notes='  первая\n\nвторая   строка  ')
        _, body = services.compose_notification(task, Task.Stage.SNOOZED, self.now + timedelta(hours=1), self.profile)
        self.assertEqual(body, 'первая вторая строка')

    def test_push_payload_contains_actions(self):
        task = self._task()
        task.save()
        log = NotificationLog.objects.create(
            user=self.user, task=task, kind=NotificationLog.Kind.DUE, title='T', body='B'
        )
        payload = services.build_push_payload(task, log, Task.Stage.DUE, self.profile)
        self.assertEqual(payload['task_id'], task.pk)
        self.assertEqual(payload['action_token'], str(self.profile.action_token))
        self.assertEqual(payload['kind'], 'due')
        self.assertEqual([a['action'] for a in payload['actions']], ['start', 'done'])
        self.assertTrue(payload['require_interaction'])
        self.assertIn(f'/day/{task.date.isoformat()}/?task={task.pk}', payload['url'])

    def test_advance_payload_not_require_interaction(self):
        task = self._task()
        task.save()
        log = NotificationLog.objects.create(
            user=self.user, task=task, kind=NotificationLog.Kind.ADVANCE, title='T', body='B'
        )
        payload = services.build_push_payload(task, log, Task.Stage.ADVANCE, self.profile)
        self.assertFalse(payload['require_interaction'])


@patch('daybook.push.send_web_push', return_value=PUSH_OK)
class ProcessNotificationsTests(TestCase):
    def setUp(self):
        self.user = make_user()
        self.profile = services.get_profile(self.user)
        self.profile.quiet_hours_enabled = False
        self.profile.save()
        self.tz = timezone.get_current_timezone()

    def _task(self, **kwargs):
        defaults = {
            'user': self.user,
            'title': 'Оплатить интернет',
            'date': date(2026, 12, 27),
            'due_time': time(12, 0),
            'remind_before': 15,
            'repeat_interval': 10,
            'status': Task.Status.PLANNED,
        }
        defaults.update(kwargs)
        return Task.objects.create(**defaults)

    def test_full_cycle_advance_due_repeat_repeat(self, mock_push):
        make_subscription(self.user)
        task = self._task()
        t_adv = datetime(2026, 12, 27, 11, 45, tzinfo=self.tz)
        t_due = datetime(2026, 12, 27, 12, 0, tzinfo=self.tz)
        t_rep1 = datetime(2026, 12, 27, 12, 10, tzinfo=self.tz)
        t_rep2 = datetime(2026, 12, 27, 12, 20, tzinfo=self.tz)
        services.initial_schedule(task, t_adv - timedelta(minutes=1))
        task.save()
        self.assertEqual(task.next_notify_at, t_adv)

        fired = services.process_due_notifications(t_adv)
        self.assertEqual(len(fired), 1)
        self.assertEqual(fired[0].kind, NotificationLog.Kind.ADVANCE)
        task.refresh_from_db()
        self.assertEqual(task.notify_stage, Task.Stage.DUE)
        self.assertEqual(task.next_notify_at, t_due)
        self.assertEqual(task.notify_count, 1)

        fired = services.process_due_notifications(t_due)
        self.assertEqual(fired[0].kind, NotificationLog.Kind.DUE)
        task.refresh_from_db()
        self.assertEqual(task.notify_stage, Task.Stage.REPEAT)
        self.assertEqual(task.next_notify_at, t_rep1)

        fired = services.process_due_notifications(t_rep1)
        self.assertEqual(fired[0].kind, NotificationLog.Kind.REPEAT)
        task.refresh_from_db()
        self.assertEqual(task.next_notify_at, t_rep2)
        self.assertEqual(task.notify_count, 3)

        fired = services.process_due_notifications(t_rep2 - timedelta(seconds=1))
        self.assertEqual(fired, [])

        fired = services.process_due_notifications(t_rep2)
        self.assertEqual(len(fired), 1)
        self.assertEqual(task.notifications.count(), 4)
        self.assertEqual(mock_push.call_count, 4)
        # Повтор в 12:20 → следующий в 12:30
        task.refresh_from_db()
        self.assertEqual(task.next_notify_at, t_rep2 + timedelta(minutes=10))

    def test_not_fired_twice_for_same_time(self, mock_push):
        make_subscription(self.user)
        task = self._task(
            due_time=time(9, 0), next_notify_at=datetime(2026, 12, 27, 10, 0, tzinfo=self.tz),
            notify_stage=Task.Stage.REPEAT,
        )
        now = datetime(2026, 12, 27, 10, 5, tzinfo=self.tz)
        first = services.process_due_notifications(now)
        second = services.process_due_notifications(now)
        self.assertEqual(len(first), 1)
        self.assertEqual(second, [])
        self.assertEqual(mock_push.call_count, 1)

    def test_stops_after_started(self, mock_push):
        task = self._task(next_notify_at=datetime(2026, 12, 27, 12, 0, tzinfo=self.tz),
                          notify_stage=Task.Stage.DUE)
        services.apply_status(task, Task.Status.IN_PROGRESS, datetime(2026, 12, 27, 11, 59, tzinfo=self.tz))
        fired = services.process_due_notifications(datetime(2026, 12, 27, 12, 30, tzinfo=self.tz))
        self.assertEqual(fired, [])
        self.assertEqual(mock_push.call_count, 0)

    def test_stops_after_done(self, mock_push):
        task = self._task(next_notify_at=datetime(2026, 12, 27, 12, 0, tzinfo=self.tz),
                          notify_stage=Task.Stage.DUE)
        services.apply_status(task, Task.Status.DONE, datetime(2026, 12, 27, 11, 50, tzinfo=self.tz))
        fired = services.process_due_notifications(datetime(2026, 12, 27, 13, 0, tzinfo=self.tz))
        self.assertEqual(fired, [])
        self.assertEqual(mock_push.call_count, 0)

    def test_new_overdue_task_fires_immediately(self, mock_push):
        now = datetime(2026, 12, 27, 15, 0, tzinfo=self.tz)
        task = Task(user=self.user, title='Просроченная', date=date(2026, 12, 27), due_time=time(12, 0))
        services.initial_schedule(task, now)
        task.save()
        self.assertEqual(task.next_notify_at, now)
        fired = services.process_due_notifications(now)
        self.assertEqual(len(fired), 1)
        self.assertEqual(fired[0].kind, NotificationLog.Kind.REPEAT)
        task.refresh_from_db()
        self.assertEqual(task.next_notify_at, now + timedelta(minutes=10))

    def test_quiet_hours_apply_to_repeats_only(self, mock_push):
        self.profile.quiet_hours_enabled = True
        self.profile.quiet_start = time(23, 0)
        self.profile.quiet_end = time(8, 0)
        self.profile.save()
        # «Пора» в 23:05 придёт как обычно, а повтор перенесётся на 08:00
        task = self._task(due_time=time(23, 5), remind_before=0)
        due = datetime(2026, 12, 27, 23, 5, tzinfo=self.tz)
        services.initial_schedule(task, due - timedelta(minutes=5))
        task.save()
        self.assertEqual(task.next_notify_at, due)
        fired = services.process_due_notifications(due)
        self.assertEqual(len(fired), 1)
        self.assertEqual(fired[0].kind, NotificationLog.Kind.DUE)
        task.refresh_from_db()
        self.assertEqual(task.next_notify_at, datetime(2026, 12, 28, 8, 0, tzinfo=self.tz))
        # В 23:59 и в 03:00 ничего не отправляется
        self.assertEqual(services.process_due_notifications(datetime(2026, 12, 27, 23, 59, tzinfo=self.tz)), [])
        self.assertEqual(services.process_due_notifications(datetime(2026, 12, 28, 3, 0, tzinfo=self.tz)), [])
        # А в 08:00 — повтор
        fired = services.process_due_notifications(datetime(2026, 12, 28, 8, 0, tzinfo=self.tz))
        self.assertEqual(len(fired), 1)
        self.assertEqual(fired[0].kind, NotificationLog.Kind.REPEAT)

    def test_local_log_when_no_subscriptions(self, mock_push):
        task = self._task(next_notify_at=datetime(2026, 12, 27, 12, 0, tzinfo=self.tz),
                          notify_stage=Task.Stage.DUE)
        now = datetime(2026, 12, 27, 12, 0, tzinfo=self.tz)
        fired = services.process_due_notifications(now)
        log = fired[0]
        log.refresh_from_db()
        self.assertFalse(log.push_sent)
        self.assertEqual(log.push_total, 0)
        self.assertEqual(log.push_ok, 0)
        mock_push.assert_not_called()

    def test_push_sent_updates_log_and_subscription(self, mock_push):
        sub = make_subscription(self.user)
        task = self._task(next_notify_at=datetime(2026, 12, 27, 12, 0, tzinfo=self.tz),
                          notify_stage=Task.Stage.DUE)
        now = datetime(2026, 12, 27, 12, 0, tzinfo=self.tz)
        fired = services.process_due_notifications(now)
        log = NotificationLog.objects.get(pk=fired[0].pk)
        self.assertTrue(log.push_sent)
        self.assertEqual(log.push_total, 1)
        self.assertEqual(log.push_ok, 1)
        sub.refresh_from_db()
        self.assertIsNotNone(sub.last_success_at)
        self.assertEqual(sub.failure_count, 0)
        mock_push.assert_called_once()
        args, _ = mock_push.call_args
        subscription_info, payload = args
        self.assertEqual(payload['task_id'], task.pk)
        self.assertEqual(payload['action_token'], str(self.profile.action_token))
        self.assertEqual(subscription_info.endpoint, sub.endpoint)

    def test_gone_subscription_deleted(self, mock_push):
        mock_push.return_value = (False, 410, 'Gone')
        sub = make_subscription(self.user)
        self._task(next_notify_at=datetime(2026, 12, 27, 12, 0, tzinfo=self.tz),
                   notify_stage=Task.Stage.DUE)
        fired = services.process_due_notifications(datetime(2026, 12, 27, 12, 0, tzinfo=self.tz))
        self.assertFalse(fired[0].push_sent)
        self.assertFalse(PushSubscription.objects.filter(pk=sub.pk).exists())

    def test_repeated_failures_deactivate_subscription(self, mock_push):
        mock_push.return_value = (False, 500, 'Server error')
        sub = make_subscription(self.user)
        sub.failure_count = 6
        sub.save()
        self._task(next_notify_at=datetime(2026, 12, 27, 12, 0, tzinfo=self.tz),
                   notify_stage=Task.Stage.DUE)
        services.process_due_notifications(datetime(2026, 12, 27, 12, 0, tzinfo=self.tz))
        sub.refresh_from_db()
        self.assertEqual(sub.failure_count, 7)
        self.assertTrue(sub.active)
        # Ещё одна ошибка — подписка отключается
        self._task(next_notify_at=datetime(2026, 12, 27, 12, 5, tzinfo=self.tz),
                   notify_stage=Task.Stage.DUE, title='Вторая')
        services.process_due_notifications(datetime(2026, 12, 27, 12, 5, tzinfo=self.tz))
        sub.refresh_from_db()
        self.assertEqual(sub.failure_count, 8)
        self.assertFalse(sub.active)

    def test_inactive_subscription_not_used(self, mock_push):
        sub = make_subscription(self.user, endpoint='https://push.example.com/send/off')
        sub.active = False
        sub.save()
        self._task(next_notify_at=datetime(2026, 12, 27, 12, 0, tzinfo=self.tz),
                   notify_stage=Task.Stage.DUE)
        fired = services.process_due_notifications(datetime(2026, 12, 27, 12, 0, tzinfo=self.tz))
        self.assertEqual(fired[0].push_total, 0)
        mock_push.assert_not_called()

    def test_processes_tasks_of_all_users(self, mock_push):
        other = make_user('boris')
        now = datetime(2026, 12, 27, 12, 0, tzinfo=self.tz)
        Task.objects.create(user=other, title='Чужая', date=date(2026, 12, 27),
                            due_time=time(12, 0), next_notify_at=now, notify_stage=Task.Stage.DUE)
        self._task(next_notify_at=now, notify_stage=Task.Stage.DUE)
        fired = services.process_due_notifications(now)
        self.assertEqual(len(fired), 2)
        self.assertEqual({log.user for log in fired}, {self.user, other})
        mine = next(log for log in fired if log.user == self.user)
        theirs = next(log for log in fired if log.user == other)
        self.assertEqual(mine.title, 'Пора выполнять: Оплатить интернет')
        self.assertEqual(theirs.title, 'Пора выполнять: Чужая')

    def test_send_test_notification(self, mock_push):
        sub = make_subscription(self.user)
        log, total, ok = services.send_test_notification(self.user)
        self.assertEqual((total, ok), (1, 1))
        log.refresh_from_db()
        self.assertEqual(log.kind, NotificationLog.Kind.TEST)
        self.assertTrue(log.push_sent)
        mock_push.assert_called_once()
        args, _ = mock_push.call_args
        subscription_info, payload = args
        self.assertEqual(payload['type'], 'test')
        self.assertEqual(payload['url'], '/today/')
        self.assertEqual(sub.endpoint, subscription_info.endpoint)

    def test_log_to_dict(self, mock_push):
        task = self._task(next_notify_at=datetime(2026, 12, 27, 12, 0, tzinfo=self.tz),
                          notify_stage=Task.Stage.DUE)
        fired = services.process_due_notifications(datetime(2026, 12, 27, 12, 0, tzinfo=self.tz))
        data = services.log_to_dict(NotificationLog.objects.select_related('task').get(pk=fired[0].pk))
        self.assertEqual(data['task_id'], task.pk)
        self.assertEqual(data['kind'], 'due')
        self.assertEqual(data['url'], f'/day/2026-12-27/?task={task.pk}')
        self.assertFalse(data['push_sent'])
        self.assertIn('created_ts', data)
        test_log = NotificationLog.objects.create(user=self.user, kind=NotificationLog.Kind.TEST, title='T')
        self.assertEqual(services.log_to_dict(test_log)['url'], '/today/')


@patch('daybook.push.send_web_push', return_value=PUSH_OK)
class ManagementCommandTests(TestCase):
    def test_process_reminders_once(self, mock_push):
        user = make_user()
        tz = timezone.get_current_timezone()
        now = timezone.now()
        Task.objects.create(
            user=user, title='Горящая задача', date=timezone.localdate(),
            due_time=(now - timedelta(minutes=5)).time(),
            next_notify_at=now - timedelta(minutes=1), notify_stage=Task.Stage.REPEAT,
        )
        from io import StringIO

        out = StringIO()
        call_command('process_reminders', stdout=out)
        self.assertIn('Отправлено напоминаний: 1', out.getvalue())
        self.assertEqual(NotificationLog.objects.filter(user=user).count(), 1)

    def test_process_reminders_nothing(self, mock_push):
        from io import StringIO

        out = StringIO()
        call_command('process_reminders', stdout=out)
        self.assertIn('Напоминаний к отправке нет', out.getvalue())

    def test_run_reminders_once(self, mock_push):
        from io import StringIO

        out = StringIO()
        call_command('run_reminders', '--once', '--interval', '2', stdout=out)
        self.assertIn('Планировщик напоминаний запущен', out.getvalue())


# ===========================================================================
# VAPID
# ===========================================================================

class VapidTests(TestCase):
    def setUp(self):
        self._saved = (push._vapid_obj, push._public_key_b64)

    def tearDown(self):
        push._vapid_obj, push._public_key_b64 = self._saved

    def test_generate_keys_and_load_without_deadlock(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / '.vapid_keys.json'
            with override_settings(VAPID_KEYS_FILE=str(path), VAPID_PUBLIC_KEY='', VAPID_PRIVATE_KEY=''):
                push._vapid_obj = None
                push._public_key_b64 = None
                data = push.generate_vapid_keys()
                self.assertTrue(path.exists())
                self.assertEqual(len(data['public_key']), 87)
                self.assertIn('BEGIN PRIVATE KEY', data['private_pem'])
                # Повторный вызов не пересоздаёт ключи
                self.assertEqual(push.generate_vapid_keys(), data)

                push._vapid_obj = None
                push._public_key_b64 = None
                vapid_obj, public_b64 = push.get_vapid()
                self.assertIsNotNone(vapid_obj)
                self.assertEqual(public_b64, data['public_key'])
                self.assertEqual(push.get_public_key(), data['public_key'])

    def test_env_private_key_supported(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'keys.json'
            with override_settings(VAPID_KEYS_FILE=str(path), VAPID_PUBLIC_KEY='', VAPID_PRIVATE_KEY=''):
                data = push.generate_vapid_keys()
            push._vapid_obj = None
            push._public_key_b64 = None
            with override_settings(
                VAPID_KEYS_FILE=str(Path(tmp) / 'missing.json'),
                VAPID_PRIVATE_KEY=data['private_pem'].replace('\n', '\\n'),
                VAPID_PUBLIC_KEY='',
            ):
                _, public_b64 = push.get_vapid()
                self.assertEqual(public_b64, data['public_key'])

    def test_public_key_from_project_file(self):
        key = push.get_public_key()
        if push.PUSH_AVAILABLE:
            self.assertEqual(len(key), 87)
        else:  # pragma: no cover
            self.assertEqual(key, '')


# ===========================================================================
# API задач
# ===========================================================================

class TaskApiAuthTests(TestCase):
    def test_anonymous_gets_401(self):
        client = Client()
        for url in [
            reverse('api_tasks'),
            reverse('api_task_detail', args=[1]),
            reverse('api_task_status', args=[1]),
            reverse('api_task_snooze', args=[1]),
            reverse('api_push_key'),
            reverse('api_push_subscribe'),
            reverse('api_push_unsubscribe'),
            reverse('api_push_test'),
            reverse('api_feed'),
        ]:
            response = client.get(url)
            self.assertEqual(response.status_code, 401, url)
            self.assertFalse(response.json()['ok'])

    def test_method_not_allowed(self):
        user = make_user()
        client = Client()
        client.force_login(user)
        response = client.put(reverse('api_tasks'), data='{}', content_type='application/json')
        self.assertEqual(response.status_code, 405)
        response = client.get(reverse('api_task_status', args=[1]))
        self.assertEqual(response.status_code, 405)


class TaskApiCrudTests(ApiTestCase):
    def test_create_task_with_defaults(self):
        self.profile.default_remind_before = 30
        self.profile.default_repeat_interval = 15
        self.profile.save()
        tomorrow = (timezone.localdate() + timedelta(days=1)).isoformat()
        response = self.post_json(reverse('api_tasks'), {
            'title': '  Сходить к врачу  ',
            'date': tomorrow,
            'time': '10:30',
            'priority': 'high',
            'notes': 'Взять полис',
        })
        self.assertEqual(response.status_code, 201)
        data = response.json()
        self.assertTrue(data['ok'])
        task = data['task']
        self.assertEqual(task['title'], 'Сходить к врачу')
        self.assertEqual(task['date'], tomorrow)
        self.assertEqual(task['time'], '10:30')
        self.assertFalse(task['is_all_day'])
        self.assertEqual(task['priority'], 'high')
        self.assertEqual(task['status'], 'planned')
        self.assertEqual(task['remind_before'], 30)
        self.assertEqual(task['repeat_interval'], 15)
        self.assertEqual(task['remind_label'], 'За 30 минут')
        self.assertEqual(task['repeat_label'], 'Каждые 15 минут')
        self.assertEqual(task['notify_stage'], 'advance')
        self.assertIsNotNone(task['next_notify_ts'])
        self.assertNotIn('overdue', [k for k, v in task.items() if v is True and k != 'overdue'])
        self.assertFalse(task['overdue'])
        self.assertEqual(Task.objects.count(), 1)
        self.assertEqual(Task.objects.get().user, self.user)

    def test_create_task_with_explicit_reminders(self):
        response = self.post_json(reverse('api_tasks'), {
            'title': 'Без времени',
            'date': timezone.localdate().isoformat(),
            'time': None,
            'remind_before': 0,
            'repeat_interval': 60,
        })
        self.assertEqual(response.status_code, 201)
        task = response.json()['task']
        self.assertIsNone(task['time'])
        self.assertTrue(task['is_all_day'])
        self.assertEqual(task['remind_label'], 'Вовремя')
        self.assertEqual(task['repeat_label'], 'Каждый час')

    def test_create_validation_errors(self):
        response = self.post_json(reverse('api_tasks'), {
            'title': '   ',
            'date': '2026-13-40',
            'time': '25:99',
            'priority': 'urgent',
            'remind_before': -5,
            'repeat_interval': 0,
        })
        self.assertEqual(response.status_code, 400)
        data = response.json()
        self.assertFalse(data['ok'])
        self.assertEqual(data['error'], 'Проверьте заполнение полей.')
        self.assertEqual(
            set(data['errors'].keys()),
            {'title', 'date', 'time', 'priority', 'remind_before', 'repeat_interval'},
        )
        self.assertEqual(Task.objects.count(), 0)

    def test_create_rejects_out_of_range_values(self):
        response = self.post_json(reverse('api_tasks'), {
            'title': 'x' * 201,
            'date': '1999-01-01',
            'remind_before': 99999,
            'repeat_interval': 100000,
            'notes': 'y' * 2001,
        })
        self.assertEqual(response.status_code, 400)
        errors = response.json()['errors']
        for field in ('title', 'date', 'remind_before', 'repeat_interval', 'notes'):
            self.assertIn(field, errors)

    def test_create_rejects_bool_as_number(self):
        response = self.post_json(reverse('api_tasks'), {
            'title': 'Задача',
            'date': timezone.localdate().isoformat(),
            'remind_before': True,
            'repeat_interval': False,
        })
        self.assertEqual(response.status_code, 400)
        self.assertIn('remind_before', response.json()['errors'])
        self.assertIn('repeat_interval', response.json()['errors'])

    def test_invalid_json(self):
        response = self.client.post(reverse('api_tasks'), data='{not json', content_type='application/json')
        self.assertEqual(response.status_code, 400)
        self.assertFalse(response.json()['ok'])

    def test_non_object_json(self):
        response = self.client.post(reverse('api_tasks'), data='[1,2,3]', content_type='application/json')
        self.assertEqual(response.status_code, 400)

    def test_empty_body_on_post(self):
        response = self.client.post(reverse('api_tasks'), data='', content_type='application/json')
        self.assertEqual(response.status_code, 400)
        self.assertIn('title', response.json()['errors'])

    def test_range_listing_filters_and_sorts(self):
        d1, d2 = date(2026, 12, 10), date(2026, 12, 11)
        Task.objects.create(user=self.user, title='Весь день', date=d1, due_time=None, priority='high')
        Task.objects.create(user=self.user, title='Позже', date=d1, due_time=time(18, 0))
        Task.objects.create(user=self.user, title='Раньше низкий', date=d1, due_time=time(9, 0), priority='low')
        Task.objects.create(user=self.user, title='Раньше высокий', date=d1, due_time=time(9, 0), priority='high')
        Task.objects.create(user=self.user, title='Второй день', date=d2, due_time=time(8, 0))
        Task.objects.create(user=self.other, title='Чужая', date=d1, due_time=time(10, 0))
        response = self.client.get(reverse('api_tasks'), {'start': '2026-12-10', 'end': '2026-12-11'})
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data['range'], {'start': '2026-12-10', 'end': '2026-12-11'})
        titles = [t['title'] for t in data['tasks']]
        self.assertEqual(titles, ['Раньше высокий', 'Раньше низкий', 'Позже', 'Весь день', 'Второй день'])

    def test_range_single_day(self):
        Task.objects.create(user=self.user, title='Сегодня', date=date(2026, 12, 10))
        Task.objects.create(user=self.user, title='Завтра', date=date(2026, 12, 11))
        response = self.client.get(reverse('api_tasks'), {'start': '2026-12-10', 'end': '2026-12-10'})
        self.assertEqual([t['title'] for t in response.json()['tasks']], ['Сегодня'])

    def test_range_validation(self):
        url = reverse('api_tasks')
        self.assertEqual(self.client.get(url, {'start': '2026-12-10', 'end': '2026-12-01'}).status_code, 400)
        self.assertEqual(self.client.get(url, {'start': 'bad', 'end': '2026-12-01'}).status_code, 400)
        self.assertEqual(
            self.client.get(url, {'start': '2026-01-01', 'end': '2030-01-01'}).status_code, 400
        )
        # Один параметр — диапазон из одного дня
        response = self.client.get(url, {'start': '2026-12-10'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['range'], {'start': '2026-12-10', 'end': '2026-12-10'})

    def test_scopes_and_counts(self):
        now = timezone.now()
        local_today = timezone.localdate()
        past = Task.objects.create(
            user=self.user, title='Просрочена', date=local_today - timedelta(days=1),
            due_time=time(10, 0), remind_before=0,
        )
        services.initial_schedule(past, now)
        future = Task.objects.create(
            user=self.user, title='Впереди', date=local_today + timedelta(days=2),
            due_time=time(10, 0), remind_before=0,
        )
        services.initial_schedule(future, now)
        done = Task.objects.create(
            user=self.user, title='Сделана', date=local_today, due_time=time(9, 0),
            status=Task.Status.DONE, completed_at=now,
        )
        in_progress = Task.objects.create(
            user=self.user, title='В работе', date=local_today - timedelta(days=3),
            due_time=time(9, 0), status=Task.Status.IN_PROGRESS,
        )
        Task.objects.create(user=self.other, title='Чужая', date=local_today)

        url = reverse('api_tasks')
        data = self.client.get(url, {'scope': 'upcoming'}).json()
        # «Впереди» — незавершённые задачи со сроком в будущем (просроченная задача «В работе» сюда не входит)
        self.assertEqual(data['counts'], {'upcoming': 1, 'overdue': 1, 'done': 1, 'all': 4})
        self.assertEqual([t['title'] for t in data['tasks']], ['Впереди'])

        data = self.client.get(url, {'scope': 'overdue'}).json()
        self.assertEqual([t['title'] for t in data['tasks']], ['Просрочена'])
        self.assertTrue(data['tasks'][0]['overdue'])

        data = self.client.get(url, {'scope': 'done'}).json()
        self.assertEqual([t['title'] for t in data['tasks']], ['Сделана'])

        data = self.client.get(url, {'scope': 'all'}).json()
        self.assertEqual(len(data['tasks']), 4)
        self.assertNotIn('Чужая', [t['title'] for t in data['tasks']])

    def test_search_by_title_and_notes(self):
        Task.objects.create(user=self.user, title='Купить молоко', date=timezone.localdate())
        Task.objects.create(user=self.user, title='Позвонить', notes='Уточнить про МОЛОКО', date=timezone.localdate())
        Task.objects.create(user=self.user, title='Погулять', date=timezone.localdate())
        url = reverse('api_tasks')
        data = self.client.get(url, {'scope': 'all', 'q': 'молоко'}).json()
        self.assertEqual(sorted(t['title'] for t in data['tasks']), ['Купить молоко', 'Позвонить'])
        self.assertEqual(data['query'], 'молоко')
        # Счётчики считаются по всем задачам, а не по результатам поиска
        self.assertEqual(data['counts']['all'], 3)
        data = self.client.get(url, {'scope': 'all', 'q': 'нет такого'}).json()
        self.assertEqual(data['tasks'], [])

    def test_unknown_scope(self):
        response = self.client.get(reverse('api_tasks'), {'scope': 'tomorrow'})
        self.assertEqual(response.status_code, 400)

    def test_patch_title_only_is_not_reschedule(self):
        task = self.create_task()
        next_before = task.next_notify_at
        response = self.patch_json(reverse('api_task_detail', args=[task.pk]), {'title': 'Новое имя'})
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertFalse(data['rescheduled'])
        self.assertEqual(data['task']['title'], 'Новое имя')
        task.refresh_from_db()
        self.assertEqual(task.next_notify_at, next_before)

    def test_patch_time_reschedules(self):
        task = self.create_task(due_time=time(23, 50), remind_before=15)
        task.date = timezone.localdate() + timedelta(days=1)
        task.save()
        services.initial_schedule(task)
        task.save()
        response = self.patch_json(reverse('api_task_detail', args=[task.pk]), {'time': '10:00'})
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data['rescheduled'])
        self.assertEqual(data['task']['time'], '10:00')
        task.refresh_from_db()
        expected_due = services.aware_dt(task.date, time(10, 0))
        self.assertEqual(task.next_notify_at, expected_due - timedelta(minutes=15))
        self.assertEqual(task.notify_stage, Task.Stage.ADVANCE)

    def test_patch_without_changes_not_rescheduled(self):
        task = self.create_task(due_time=time(10, 0))
        task.date = timezone.localdate() + timedelta(days=1)
        task.save()
        response = self.patch_json(reverse('api_task_detail', args=[task.pk]), {'date': task.date.isoformat()})
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.json()['rescheduled'])

    def test_patch_all_day_and_reminders(self):
        task = self.create_task()
        response = self.patch_json(reverse('api_task_detail', args=[task.pk]), {
            'time': None, 'remind_before': 60, 'repeat_interval': 30, 'priority': 'low', 'notes': 'Заметка',
        })
        self.assertEqual(response.status_code, 200)
        data = response.json()['task']
        self.assertTrue(data['is_all_day'])
        self.assertEqual(data['remind_before'], 60)
        self.assertEqual(data['repeat_interval'], 30)
        self.assertEqual(data['priority'], 'low')
        self.assertEqual(data['notes'], 'Заметка')

    def test_patch_validation_error(self):
        task = self.create_task()
        response = self.patch_json(reverse('api_task_detail', args=[task.pk]), {'title': ''})
        self.assertEqual(response.status_code, 400)
        self.assertIn('title', response.json()['errors'])

    def test_foreign_task_hidden(self):
        foreign = Task.objects.create(user=self.other, title='Чужая', date=timezone.localdate())
        url = reverse('api_task_detail', args=[foreign.pk])
        self.assertEqual(self.patch_json(url, {'title': 'Взлом'}).status_code, 404)
        self.assertEqual(self.client.delete(url).status_code, 404)
        self.assertEqual(self.post_json(reverse('api_task_status', args=[foreign.pk]), {'status': 'done'}).status_code, 404)
        self.assertEqual(self.post_json(reverse('api_task_snooze', args=[foreign.pk]), {}).status_code, 404)
        foreign.refresh_from_db()
        self.assertEqual(foreign.title, 'Чужая')

    def test_delete_task(self):
        task = self.create_task()
        response = self.client.delete(reverse('api_task_detail', args=[task.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['deleted'], task.pk)
        self.assertFalse(Task.objects.filter(pk=task.pk).exists())

    def test_status_transitions(self):
        task = self.create_task()
        url = reverse('api_task_status', args=[task.pk])
        response = self.post_json(url, {'status': 'in_progress'})
        self.assertEqual(response.status_code, 200)
        data = response.json()['task']
        self.assertEqual(data['status'], 'in_progress')
        self.assertIsNone(data['next_notify_ts'])
        self.assertIsNotNone(data['started_ts'])
        self.assertEqual(data['started_label'], 'сегодня в ' + timezone.localtime(timezone.now()).strftime('%H:%M'))
        task.refresh_from_db()
        self.assertIsNone(task.next_notify_at)

        response = self.post_json(url, {'status': 'done'})
        self.assertEqual(response.status_code, 200)
        data = response.json()['task']
        self.assertEqual(data['status'], 'done')
        self.assertIsNotNone(data['completed_ts'])
        self.assertIsNotNone(data['started_ts'])

        response = self.post_json(url, {'status': 'planned'})
        self.assertEqual(response.status_code, 200)
        data = response.json()['task']
        self.assertEqual(data['status'], 'planned')
        self.assertIsNone(data['started_ts'])
        self.assertIsNone(data['completed_ts'])
        self.assertIsNotNone(data['next_notify_ts'])

    def test_status_validation(self):
        task = self.create_task()
        response = self.post_json(reverse('api_task_status', args=[task.pk]), {'status': 'whatever'})
        self.assertEqual(response.status_code, 400)
        response = self.post_json(reverse('api_task_status', args=[task.pk]), {})
        self.assertEqual(response.status_code, 400)

    def test_snooze(self):
        task = self.create_task(due_time=time(23, 55))
        before = timezone.now()
        response = self.post_json(reverse('api_task_snooze', args=[task.pk]), {})
        self.assertEqual(response.status_code, 200)
        data = response.json()['task']
        self.assertEqual(data['snoozed_minutes'], 10)
        self.assertEqual(data['notify_stage'], 'snoozed')
        task.refresh_from_db()
        self.assertGreaterEqual(task.next_notify_at, before + timedelta(minutes=10))
        self.assertLessEqual(task.next_notify_at, timezone.now() + timedelta(minutes=10))

    def test_snooze_custom_minutes(self):
        task = self.create_task()
        response = self.post_json(reverse('api_task_snooze', args=[task.pk]), {'minutes': 45})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['task']['snoozed_minutes'], 45)

    def test_snooze_validation_and_non_planned(self):
        task = self.create_task()
        url = reverse('api_task_snooze', args=[task.pk])
        self.assertEqual(self.post_json(url, {'minutes': 0}).status_code, 400)
        self.assertEqual(self.post_json(url, {'minutes': 2000}).status_code, 400)
        self.assertEqual(self.post_json(url, {'minutes': 'abc'}).status_code, 400)
        services.apply_status(task, Task.Status.IN_PROGRESS)
        self.assertEqual(self.post_json(url, {}).status_code, 400)


# ===========================================================================
# Повторяющиеся планы
# ===========================================================================

class RecurringServicesTests(TestCase):
    def setUp(self):
        self.user = make_user()
        self.profile = services.get_profile(self.user)
        self.tz = timezone.get_current_timezone()
        # Вторник, 5 января 2027
        self.now = datetime(2027, 1, 5, 10, 0, tzinfo=self.tz)

    def _series(self, **kwargs):
        defaults = {
            'user': self.user,
            'title': 'Зарядка',
            'notes': '10 минут',
            'due_time': time(8, 0),
            'priority': Task.Priority.NORMAL,
            'remind_before': 15,
            'repeat_interval': 10,
            'recurrence': TaskSeries.Recurrence.DAILY,
            'start_date': date(2027, 1, 5),
        }
        defaults.update(kwargs)
        return TaskSeries.objects.create(**defaults)

    def test_format_recurrence_label(self):
        self.assertEqual(services.format_recurrence_label('daily'), 'Каждый день')
        self.assertEqual(services.format_recurrence_label('weekdays'), 'По будням')
        self.assertEqual(services.format_recurrence_label('weekly'), 'Каждую неделю')
        self.assertEqual(services.format_recurrence_label('monthly'), 'Каждый месяц')
        self.assertEqual(services.format_recurrence_label('none'), '')

    def test_iter_occurrence_dates_daily_and_weekdays(self):
        daily = list(services.iter_occurrence_dates(
            date(2027, 1, 5), 'daily', date(2027, 1, 5), date(2027, 1, 8)
        ))
        self.assertEqual(daily, [date(2027, 1, d) for d in range(5, 9)])
        # Пятница 8 января — понедельник 11 и вторник 12; выходные пропущены
        weekdays = list(services.iter_occurrence_dates(
            date(2027, 1, 8), 'weekdays', date(2027, 1, 8), date(2027, 1, 12)
        ))
        self.assertEqual(weekdays, [date(2027, 1, 8), date(2027, 1, 11), date(2027, 1, 12)])

    def test_iter_occurrence_dates_weekly(self):
        weekly = list(services.iter_occurrence_dates(
            date(2027, 1, 5), 'weekly', date(2027, 1, 5), date(2027, 1, 20)
        ))
        self.assertEqual(weekly, [date(2027, 1, 5), date(2027, 1, 12), date(2027, 1, 19)])
        shifted = list(services.iter_occurrence_dates(
            date(2027, 1, 5), 'weekly', date(2027, 1, 14), date(2027, 1, 22)
        ))
        self.assertEqual(shifted, [date(2027, 1, 19)])

    def test_iter_occurrence_dates_monthly_clamps_to_month_end(self):
        monthly = list(services.iter_occurrence_dates(
            date(2027, 1, 31), 'monthly', date(2027, 1, 1), date(2027, 5, 5)
        ))
        self.assertEqual(
            monthly,
            [date(2027, 1, 31), date(2027, 2, 28), date(2027, 3, 31), date(2027, 4, 30)],
        )
        later = list(services.iter_occurrence_dates(
            date(2027, 1, 31), 'monthly', date(2027, 2, 1), date(2027, 3, 31)
        ))
        self.assertEqual(later, [date(2027, 2, 28), date(2027, 3, 31)])

    def test_iter_occurrence_dates_invalid_recurrence(self):
        self.assertEqual(
            list(services.iter_occurrence_dates(date(2027, 1, 5), 'yearly', date(2027, 1, 1), date(2027, 2, 1))),
            [],
        )

    def test_materialize_daily_horizon_and_fields(self):
        series = self._series()
        created = services.materialize_series(series, self.now, horizon_days=10)
        self.assertEqual(len(created), 11)  # 5–15 января включительно
        series.refresh_from_db()
        self.assertEqual(series.generated_until, date(2027, 1, 15))
        tasks = list(series.occurrences.order_by('date'))
        self.assertEqual(tasks[0].date, date(2027, 1, 5))
        self.assertEqual(tasks[-1].date, date(2027, 1, 15))
        for task in tasks:
            self.assertEqual(task.title, 'Зарядка')
            self.assertEqual(task.notes, '10 минут')
            self.assertEqual(task.due_time, time(8, 0))
            self.assertEqual(task.remind_before, 15)
            self.assertEqual(task.repeat_interval, 10)
            self.assertEqual(task.status, Task.Status.PLANNED)
            self.assertEqual(task.user, self.user)
        # Сегодняшнее вхождение уже просрочено по времени — напомним сразу,
        # а завтрашнее получит обычное напоминание заранее.
        self.assertEqual(tasks[0].notify_stage, Task.Stage.REPEAT)
        self.assertEqual(tasks[0].next_notify_at, self.now)
        self.assertEqual(tasks[1].notify_stage, Task.Stage.ADVANCE)
        self.assertEqual(tasks[1].next_notify_at, datetime(2027, 1, 6, 7, 45, tzinfo=self.tz))
        # Повторный вызов ничего не дублирует
        self.assertEqual(services.materialize_series(series, self.now, horizon_days=10), [])
        self.assertEqual(series.occurrences.count(), 11)

    def test_materialize_skips_past_dates(self):
        series = self._series(start_date=date(2027, 1, 1))
        created = services.materialize_series(series, self.now, horizon_days=3)
        self.assertEqual([t.date for t in created], [
            date(2027, 1, 5), date(2027, 1, 6), date(2027, 1, 7), date(2027, 1, 8),
        ])

    def test_materialize_future_start(self):
        series = self._series(start_date=date(2027, 1, 10))
        created = services.materialize_series(series, self.now, horizon_days=10)
        self.assertEqual([t.date for t in created], [date(2027, 1, d) for d in range(10, 16)])

    def test_materialize_weekdays_skips_weekend(self):
        series = self._series(
            recurrence=TaskSeries.Recurrence.WEEKDAYS,
            start_date=date(2027, 1, 9),  # суббота
        )
        created = services.materialize_series(series, self.now, horizon_days=10)
        self.assertEqual([t.date for t in created], [date(2027, 1, d) for d in range(11, 16)])
        for task in created:
            self.assertLess(task.date.weekday(), 5)

    def test_materialize_monthly(self):
        late_now = datetime(2027, 1, 31, 10, 0, tzinfo=self.tz)
        series = self._series(
            recurrence=TaskSeries.Recurrence.MONTHLY,
            start_date=date(2027, 1, 31),
        )
        created = services.materialize_series(series, late_now, horizon_days=70)
        self.assertEqual(
            [t.date for t in created],
            [date(2027, 1, 31), date(2027, 2, 28), date(2027, 3, 31)],
        )

    def test_create_series_task_returns_first_occurrence(self):
        cleaned = {
            'title': 'Зарядка', 'notes': '', 'date': date(2027, 1, 5),
            'due_time': time(8, 0), 'priority': Task.Priority.NORMAL,
            'remind_before': 15, 'repeat_interval': 10,
        }
        series, first = services.create_series_task(self.user, cleaned, 'daily', self.now)
        self.assertEqual(first.date, date(2027, 1, 5))
        self.assertEqual(first.series, series)
        self.assertEqual(series.start_date, date(2027, 1, 5))
        self.assertEqual(series.generated_until, date(2027, 1, 5) + timedelta(days=90))
        self.assertEqual(series.occurrences.count(), 91)

    def test_create_series_task_weekdays_from_weekend(self):
        cleaned = {
            'title': 'Отчёт', 'notes': '', 'date': date(2027, 1, 9),
            'due_time': None, 'priority': Task.Priority.NORMAL,
            'remind_before': 15, 'repeat_interval': 10,
        }
        series, first = services.create_series_task(self.user, cleaned, 'weekdays', self.now)
        self.assertEqual(series.start_date, date(2027, 1, 9))
        self.assertEqual(first.date, date(2027, 1, 11))  # понедельник
        self.assertEqual(series.occurrences.filter(date__week_day=1).count(), 0)

    def test_ensure_series_materialized_refills_horizon(self):
        series = self._series(generated_until=date(2027, 1, 15))
        created = services.ensure_series_materialized(self.now)
        self.assertEqual(created, 80)  # 16 января — 5 апреля включительно
        series.refresh_from_db()
        self.assertEqual(series.generated_until, date(2027, 4, 5))
        self.assertEqual(services.ensure_series_materialized(self.now), 0)
        self.assertEqual(series.occurrences.count(), 80)

    def test_ensure_series_for_range_extends_and_caps(self):
        series = self._series()
        other_series = TaskSeries.objects.create(
            user=make_user('vera'), title='Чужая', recurrence='daily',
            start_date=date(2027, 1, 5), due_time=time(8, 0),
        )
        services.ensure_series_for_range(self.user, date(2027, 1, 5) + timedelta(days=120), self.now)
        series.refresh_from_db()
        self.assertEqual(series.generated_until, date(2027, 1, 5) + timedelta(days=120))
        self.assertEqual(series.occurrences.count(), 121)
        # Дальше 366 дней горизонт не растягивается
        services.ensure_series_for_range(self.user, date(2027, 1, 5) + timedelta(days=400), self.now)
        series.refresh_from_db()
        self.assertEqual(series.generated_until, date(2027, 1, 5) + timedelta(days=366))
        self.assertEqual(series.occurrences.count(), 367)
        # Чужая серия не тронута
        other_series.refresh_from_db()
        self.assertIsNone(other_series.generated_until)
        self.assertEqual(other_series.occurrences.count(), 0)

    def test_expire_missed_series_tasks(self):
        series = self._series(start_date=date(2027, 1, 4))
        past_planned = Task.objects.create(
            user=self.user, series=series, title='Пропущенная', date=date(2027, 1, 4),
            status=Task.Status.PLANNED, next_notify_at=self.now,
        )
        past_progress = Task.objects.create(
            user=self.user, series=series, title='Начатая вчера', date=date(2027, 1, 3),
            status=Task.Status.IN_PROGRESS, next_notify_at=self.now,
        )
        today_planned = Task.objects.create(
            user=self.user, series=series, title='Сегодняшняя', date=date(2027, 1, 5),
            status=Task.Status.PLANNED, next_notify_at=self.now,
        )
        past_standalone = Task.objects.create(
            user=self.user, title='Обычная', date=date(2027, 1, 4),
            status=Task.Status.PLANNED, next_notify_at=self.now,
        )
        self.assertEqual(services.expire_missed_series_tasks(self.now), 2)
        for task in (past_planned, past_progress, today_planned, past_standalone):
            task.refresh_from_db()
        self.assertEqual(past_planned.status, Task.Status.MISSED)
        self.assertIsNone(past_planned.next_notify_at)
        self.assertEqual(past_progress.status, Task.Status.MISSED)
        self.assertEqual(today_planned.status, Task.Status.PLANNED)
        self.assertEqual(today_planned.next_notify_at, self.now)
        self.assertEqual(past_standalone.status, Task.Status.PLANNED)

    def test_process_due_notifications_expires_and_extends_series(self):
        early = datetime(2027, 1, 5, 7, 0, tzinfo=self.tz)
        series = self._series(start_date=date(2027, 1, 4), generated_until=date(2027, 1, 4))
        past = Task.objects.create(
            user=self.user, series=series, title='Зарядка', date=date(2027, 1, 4),
            due_time=time(8, 0), status=Task.Status.PLANNED, next_notify_at=early,
        )
        fired = services.process_due_notifications(now=early)
        self.assertEqual(fired, [])
        past.refresh_from_db()
        self.assertEqual(past.status, Task.Status.MISSED)
        series.refresh_from_db()
        self.assertEqual(series.generated_until, date(2027, 1, 5) + timedelta(days=90))
        self.assertTrue(series.occurrences.filter(date=date(2027, 1, 5)).exists())
        self.assertEqual(NotificationLog.objects.count(), 0)

    def test_apply_status_missed(self):
        task = Task.objects.create(
            user=self.user, title='Задача', date=date(2027, 1, 4),
            status=Task.Status.PLANNED, next_notify_at=self.now,
        )
        services.apply_status(task, Task.Status.MISSED, self.now)
        task.refresh_from_db()
        self.assertEqual(task.status, Task.Status.MISSED)
        self.assertIsNone(task.next_notify_at)

    def test_update_series_occurrence_fields_and_reschedule(self):
        series = self._series()
        services.materialize_series(series, self.now, horizon_days=5)
        future = series.occurrences.get(date=date(2027, 1, 8))
        cleaned = {
            'title': 'Утренняя зарядка', 'notes': '15 минут', 'date': series.start_date,
            'due_time': time(9, 0), 'priority': Task.Priority.NORMAL,
            'remind_before': 15, 'repeat_interval': 10, 'recurrence': 'daily',
        }
        result, rescheduled = services.update_series_occurrence(future, cleaned, self.now)
        self.assertTrue(rescheduled)
        self.assertEqual(result.pk, future.pk)
        series.refresh_from_db()
        self.assertEqual(series.title, 'Утренняя зарядка')
        self.assertEqual(series.due_time, time(9, 0))
        future.refresh_from_db()
        self.assertEqual(future.title, 'Утренняя зарядка')
        self.assertEqual(future.due_time, time(9, 0))
        self.assertEqual(future.next_notify_at, datetime(2027, 1, 8, 8, 45, tzinfo=self.tz))
        self.assertTrue(all(t.title == 'Утренняя зарядка' for t in series.occurrences.all()))

    def test_update_series_occurrence_recurrence_and_start(self):
        series = self._series()
        services.materialize_series(series, self.now, horizon_days=10)
        today_occ = series.occurrences.get(date=date(2027, 1, 5))
        cleaned = {
            'title': 'Зарядка', 'notes': '10 минут', 'date': date(2027, 1, 6),
            'due_time': time(8, 0), 'priority': Task.Priority.NORMAL,
            'remind_before': 15, 'repeat_interval': 10, 'recurrence': 'weekly',
        }
        result, rescheduled = services.update_series_occurrence(today_occ, cleaned, self.now)
        self.assertTrue(rescheduled)
        self.assertIsNotNone(result)
        series.refresh_from_db()
        self.assertEqual(series.recurrence, TaskSeries.Recurrence.WEEKLY)
        self.assertEqual(series.start_date, date(2027, 1, 6))
        dates = list(series.occurrences.order_by('date').values_list('date', flat=True))
        self.assertEqual(dates[:2], [date(2027, 1, 6), date(2027, 1, 13)])
        self.assertTrue(all(d.weekday() == 2 for d in dates))
        self.assertEqual(result.date, date(2027, 1, 6))

    def test_update_series_occurrence_keeps_done_future(self):
        series = self._series()
        services.materialize_series(series, self.now, horizon_days=5)
        done_future = series.occurrences.get(date=date(2027, 1, 8))
        services.apply_status(done_future, Task.Status.DONE, self.now)
        cleaned = {
            'title': 'Новая зарядка', 'notes': '', 'date': series.start_date,
            'due_time': time(8, 0), 'priority': Task.Priority.NORMAL,
            'remind_before': 15, 'repeat_interval': 10, 'recurrence': 'weekly',
        }
        today_occ = series.occurrences.get(date=date(2027, 1, 5))
        services.update_series_occurrence(today_occ, cleaned, self.now)
        tasks = list(series.occurrences.order_by('date'))
        self.assertEqual(
            [(t.date, t.status) for t in tasks[:2]],
            [(date(2027, 1, 5), Task.Status.PLANNED), (date(2027, 1, 8), Task.Status.DONE)],
        )
        self.assertEqual(len(tasks), 14)  # 13 вторников + сохранённое выполненное 8 января
        for removed in (6, 7, 9, 10):
            self.assertNotIn(date(2027, 1, removed), [t.date for t in tasks])
        self.assertEqual(tasks[1].title, 'Новая зарядка')

    def test_update_series_occurrence_stop_series(self):
        series = self._series()
        services.materialize_series(series, self.now, horizon_days=5)
        done_occ = series.occurrences.get(date=date(2027, 1, 6))
        services.apply_status(done_occ, Task.Status.DONE, self.now)
        today_occ = series.occurrences.get(date=date(2027, 1, 5))
        cleaned = {
            'title': 'Разовый план', 'notes': '', 'date': series.start_date,
            'due_time': None, 'priority': Task.Priority.NORMAL,
            'remind_before': 15, 'repeat_interval': 10, 'recurrence': 'none',
        }
        result, rescheduled = services.update_series_occurrence(today_occ, cleaned, self.now)
        self.assertTrue(rescheduled)
        self.assertEqual(TaskSeries.objects.count(), 0)
        result.refresh_from_db()
        self.assertIsNone(result.series_id)
        self.assertEqual(result.title, 'Разовый план')
        self.assertEqual(result.status, Task.Status.PLANNED)
        self.assertEqual(result.date, date(2027, 1, 5))
        done_occ.refresh_from_db()
        self.assertIsNone(done_occ.series_id)
        self.assertEqual(done_occ.status, Task.Status.DONE)
        self.assertEqual(Task.objects.filter(user=self.user).count(), 2)

    def test_convert_task_to_series(self):
        task = Task.objects.create(
            user=self.user, title='Витамины', date=date(2027, 1, 5),
            due_time=time(9, 0), status=Task.Status.PLANNED,
        )
        cleaned = {
            'title': 'Витамины', 'notes': '', 'date': date(2027, 1, 5),
            'due_time': time(9, 0), 'priority': Task.Priority.NORMAL,
            'remind_before': 15, 'repeat_interval': 10, 'recurrence': 'daily',
        }
        result, rescheduled = services.convert_task_to_series(task, cleaned, 'daily', self.now)
        self.assertTrue(rescheduled)
        self.assertEqual(result.pk, task.pk)
        task.refresh_from_db()
        self.assertIsNotNone(task.series_id)
        series = task.series
        self.assertEqual(series.start_date, date(2027, 1, 5))
        self.assertEqual(services.get_profile(self.user), self.profile)
        self.assertEqual(series.occurrences.filter(date=date(2027, 1, 5)).count(), 1)
        self.assertEqual(series.occurrences.count(), 91)

    def test_delete_task_single_and_series(self):
        series = self._series()
        services.materialize_series(series, self.now, horizon_days=2)
        today_occ = series.occurrences.get(date=date(2027, 1, 5))
        next_occ = series.occurrences.get(date=date(2027, 1, 6))
        self.assertEqual(services.delete_task(today_occ), 1)
        self.assertTrue(TaskSeries.objects.filter(pk=series.pk).exists())
        self.assertEqual(series.occurrences.count(), 2)
        self.assertEqual(services.delete_task(next_occ, 'series'), 2)
        self.assertFalse(TaskSeries.objects.filter(pk=series.pk).exists())
        self.assertEqual(Task.objects.count(), 0)
        standalone = Task.objects.create(user=self.user, title='Обычная', date=date(2027, 1, 5))
        self.assertEqual(services.delete_task(standalone, 'series'), 1)
        self.assertEqual(Task.objects.count(), 0)


class RecurringApiTests(ApiTestCase):
    def _post_series(self, **overrides):
        today = timezone.localdate()
        payload = {
            'title': 'Зарядка',
            'notes': '',
            'date': today.isoformat(),
            'time': '08:00',
            'priority': 'normal',
            'remind_before': 15,
            'repeat_interval': 10,
            'recurrence': 'daily',
        }
        payload.update(overrides)
        response = self.post_json(reverse('api_tasks'), payload)
        self.assertEqual(response.status_code, 201)
        return response.json()['task']

    def _detail_url(self, pk, scope=None):
        url = reverse('api_task_detail', args=[pk])
        return url + ('?scope=' + scope if scope else '')

    def test_create_daily_series_via_api(self):
        today = timezone.localdate()
        task = self._post_series()
        self.assertEqual(task['recurrence'], 'daily')
        self.assertEqual(task['recurrence_label'], 'Каждый день')
        self.assertEqual(task['series_start'], today.isoformat())
        self.assertEqual(task['date'], today.isoformat())
        self.assertIsNotNone(task['series_id'])
        series = TaskSeries.objects.get(pk=task['series_id'])
        self.assertEqual(series.user, self.user)
        self.assertEqual(series.recurrence, 'daily')
        self.assertEqual(series.start_date, today)
        tasks = Task.objects.filter(series=series)
        self.assertEqual(tasks.count(), 91)
        self.assertEqual(tasks.values('date').distinct().count(), 91)
        self.assertTrue(all(t.user == self.user for t in tasks))

    def test_create_invalid_recurrence_rejected(self):
        response = self.post_json(reverse('api_tasks'), {
            'title': 'Зарядка',
            'date': timezone.localdate().isoformat(),
            'recurrence': 'yearly',
        })
        self.assertEqual(response.status_code, 400)
        data = response.json()
        self.assertIn('recurrence', data['errors'])
        self.assertEqual(Task.objects.count(), 0)
        self.assertEqual(TaskSeries.objects.count(), 0)

    def test_create_standalone_task_defaults_to_no_recurrence(self):
        response = self.post_json(reverse('api_tasks'), {
            'title': 'Обычная задача',
            'date': timezone.localdate().isoformat(),
        })
        self.assertEqual(response.status_code, 201)
        task = response.json()['task']
        self.assertIsNone(task['series_id'])
        self.assertEqual(task['recurrence'], 'none')
        self.assertEqual(task['recurrence_label'], '')
        self.assertIsNone(task['series_start'])
        self.assertEqual(TaskSeries.objects.count(), 0)

    def test_create_weekdays_series_from_weekend(self):
        today = timezone.localdate()
        days_ahead = (5 - today.weekday()) % 7  # ближайшая суббота (5)
        saturday = today + timedelta(days=days_ahead)
        task = self._post_series(date=saturday.isoformat(), recurrence='weekdays')
        self.assertEqual(task['series_start'], saturday.isoformat())
        self.assertEqual(task['date'], (saturday + timedelta(days=2)).isoformat())
        self.assertEqual(task['recurrence_label'], 'По будням')
        series = TaskSeries.objects.get(pk=task['series_id'])
        dates = list(series.occurrences.values_list('date', flat=True))
        self.assertTrue(dates)
        self.assertTrue(all(d.weekday() < 5 for d in dates))

    def test_range_returns_occurrences_and_extends_series(self):
        today = timezone.localdate()
        task = self._post_series()
        series = TaskSeries.objects.get(pk=task['series_id'])
        Task.objects.filter(series=series, date__gt=today + timedelta(days=2)).delete()
        TaskSeries.objects.filter(pk=series.pk).update(generated_until=today + timedelta(days=2))
        end = today + timedelta(days=120)
        response = self.client.get(reverse('api_tasks'), {
            'start': today.isoformat(), 'end': end.isoformat(),
        })
        self.assertEqual(response.status_code, 200)
        tasks = response.json()['tasks']
        self.assertEqual(len(tasks), 121)
        self.assertTrue(all(t['series_id'] == series.pk for t in tasks))
        series.refresh_from_db()
        self.assertEqual(series.generated_until, end)
        # Горизонт при просмотре ограничен 366 днями
        far_end = today + timedelta(days=400)
        response = self.client.get(reverse('api_tasks'), {
            'start': today.isoformat(), 'end': far_end.isoformat(),
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.json()['tasks']), 367)
        series.refresh_from_db()
        self.assertEqual(series.generated_until, today + timedelta(days=366))

    def test_list_collapses_future_series_occurrences(self):
        today = timezone.localdate()
        task = self._post_series()
        series = TaskSeries.objects.get(pk=task['series_id'])
        today_occ = series.occurrences.get(date=today)
        services.apply_status(today_occ, Task.Status.DONE, timezone.now())
        response = self.client.get(reverse('api_tasks'), {'scope': 'all'})
        self.assertEqual(response.status_code, 200)
        data = response.json()
        series_tasks = [t for t in data['tasks'] if t['series_id'] == series.pk]
        self.assertEqual(
            {(t['date'], t['status']) for t in series_tasks},
            {(today.isoformat(), 'done'), ((today + timedelta(days=1)).isoformat(), 'planned')},
        )
        self.assertEqual(data['counts']['all'], 2)
        self.assertEqual(data['counts']['done'], 1)
        upcoming = self.client.get(reverse('api_tasks'), {'scope': 'upcoming'}).json()
        self.assertEqual(len(upcoming['tasks']), 1)
        self.assertEqual(upcoming['tasks'][0]['date'], (today + timedelta(days=1)).isoformat())

    def test_past_occurrence_becomes_missed(self):
        today = timezone.localdate()
        yesterday = today - timedelta(days=1)
        task = self._post_series()
        series = TaskSeries.objects.get(pk=task['series_id'])
        today_occ = series.occurrences.get(date=today)
        Task.objects.filter(pk=today_occ.pk).update(date=yesterday, next_notify_at=timezone.now())
        response = self.client.get(reverse('api_tasks'), {
            'start': yesterday.isoformat(), 'end': yesterday.isoformat(),
        })
        self.assertEqual(response.status_code, 200)
        tasks = response.json()['tasks']
        self.assertEqual(len(tasks), 1)
        self.assertEqual(tasks[0]['status'], 'missed')
        # В «Просроченных» пропущенного нет, в «Все» — есть вместе с ближайшим будущим
        overdue = self.client.get(reverse('api_tasks'), {'scope': 'overdue'}).json()
        self.assertEqual(overdue['tasks'], [])
        self.assertEqual(overdue['counts']['overdue'], 0)
        all_data = self.client.get(reverse('api_tasks'), {'scope': 'all'}).json()
        series_tasks = [t for t in all_data['tasks'] if t['series_id'] == series.pk]
        self.assertEqual(
            {(t['date'], t['status']) for t in series_tasks},
            {(yesterday.isoformat(), 'missed'), ((today + timedelta(days=1)).isoformat(), 'planned')},
        )

    def test_patch_series_fields_updates_all_occurrences(self):
        today = timezone.localdate()
        task = self._post_series()
        series = TaskSeries.objects.get(pk=task['series_id'])
        today_occ = series.occurrences.get(date=today)
        future = series.occurrences.get(date=today + timedelta(days=3))
        response = self.patch_json(self._detail_url(today_occ.pk), {
            'title': 'Утренняя зарядка',
            'notes': '15 минут',
            'date': today.isoformat(),
            'time': '09:00',
            'priority': 'normal',
            'remind_before': 15,
            'repeat_interval': 10,
            'recurrence': 'daily',
        })
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data['rescheduled'])
        self.assertEqual(data['task']['id'], today_occ.pk)
        self.assertEqual(data['task']['title'], 'Утренняя зарядка')
        series.refresh_from_db()
        self.assertEqual(series.title, 'Утренняя зарядка')
        self.assertEqual(series.due_time, time(9, 0))
        future.refresh_from_db()
        self.assertEqual(future.title, 'Утренняя зарядка')
        self.assertEqual(future.due_time, time(9, 0))
        self.assertIsNotNone(future.next_notify_at)
        self.assertEqual(future.notify_stage, Task.Stage.ADVANCE)

    def test_patch_series_recurrence_change(self):
        today = timezone.localdate()
        task = self._post_series()
        series = TaskSeries.objects.get(pk=task['series_id'])
        today_occ = series.occurrences.get(date=today)
        response = self.patch_json(self._detail_url(today_occ.pk), {
            'title': 'Зарядка',
            'date': today.isoformat(),
            'time': '08:00',
            'recurrence': 'weekly',
        })
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data['rescheduled'])
        self.assertEqual(data['task']['recurrence'], 'weekly')
        self.assertEqual(data['task']['recurrence_label'], 'Каждую неделю')
        series.refresh_from_db()
        self.assertEqual(series.recurrence, 'weekly')
        dates = list(series.occurrences.values_list('date', flat=True))
        self.assertIn(today, dates)
        self.assertNotIn(today + timedelta(days=1), dates)
        self.assertTrue(all((d - today).days % 7 == 0 for d in dates))

    def test_patch_series_to_none_stops_recurrence(self):
        today = timezone.localdate()
        task = self._post_series()
        series = TaskSeries.objects.get(pk=task['series_id'])
        today_occ = series.occurrences.get(date=today)
        tomorrow_occ = series.occurrences.get(date=today + timedelta(days=1))
        services.apply_status(tomorrow_occ, Task.Status.DONE, timezone.now())
        response = self.patch_json(self._detail_url(today_occ.pk), {
            'title': 'Зарядка',
            'date': today.isoformat(),
            'time': '08:00',
            'recurrence': 'none',
        })
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertIsNone(data['task']['series_id'])
        self.assertEqual(data['task']['recurrence'], 'none')
        self.assertEqual(data['task']['recurrence_label'], '')
        self.assertFalse(TaskSeries.objects.filter(pk=series.pk).exists())
        self.assertEqual(Task.objects.filter(user=self.user).count(), 2)
        today_occ.refresh_from_db()
        tomorrow_occ.refresh_from_db()
        self.assertIsNone(today_occ.series_id)
        self.assertIsNone(tomorrow_occ.series_id)
        self.assertEqual(tomorrow_occ.status, Task.Status.DONE)

    def test_patch_standalone_task_turns_into_series(self):
        today = timezone.localdate()
        response = self.post_json(reverse('api_tasks'), {
            'title': 'Витамины',
            'date': today.isoformat(),
            'time': '09:00',
        })
        task = response.json()['task']
        self.assertEqual(task['recurrence'], 'none')
        self.assertIsNone(task['series_id'])
        response = self.patch_json(self._detail_url(task['id']), {'recurrence': 'daily'})
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data['rescheduled'])
        self.assertIsNotNone(data['task']['series_id'])
        self.assertEqual(data['task']['recurrence'], 'daily')
        self.assertEqual(data['task']['id'], task['id'])
        series = TaskSeries.objects.get(pk=data['task']['series_id'])
        self.assertEqual(series.occurrences.count(), 91)

    def test_delete_single_occurrence_and_whole_series(self):
        today = timezone.localdate()
        task = self._post_series()
        series = TaskSeries.objects.get(pk=task['series_id'])
        today_occ = series.occurrences.get(date=today)
        tomorrow_occ = series.occurrences.get(date=today + timedelta(days=1))
        response = self.client.delete(self._detail_url(today_occ.pk))
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data['deleted'], today_occ.pk)
        self.assertFalse(data['deleted_series'])
        self.assertEqual(data['deleted_count'], 1)
        self.assertTrue(TaskSeries.objects.filter(pk=series.pk).exists())
        self.assertEqual(series.occurrences.count(), 90)
        response = self.client.delete(self._detail_url(tomorrow_occ.pk, 'series'))
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data['deleted_series'])
        self.assertEqual(data['deleted_count'], 90)
        self.assertFalse(TaskSeries.objects.filter(pk=series.pk).exists())
        self.assertEqual(Task.objects.count(), 0)


class PackServicesTests(TestCase):
    def setUp(self):
        self.user = make_user()
        self.tz = timezone.get_current_timezone()
        # Вторник, 5 января 2027
        self.now = datetime(2027, 1, 5, 10, 0, tzinfo=self.tz)
        self.today = date(2027, 1, 5)
        self.pack = services.create_pack(
            self.user, 'Утренняя рутина', TaskSeries.Recurrence.DAILY, self.today, self.now
        )

    def _cleaned(self, **overrides):
        data = {
            'title': 'Зарядка',
            'notes': '',
            'due_time': time(8, 0),
            'priority': Task.Priority.NORMAL,
            'remind_before': 15,
            'repeat_interval': 10,
        }
        data.update(overrides)
        return data

    def _item(self, pack=None, **overrides):
        return services.create_pack_item(pack or self.pack, self._cleaned(**overrides), self.now)

    def test_create_pack_item_uses_pack_schedule_and_materializes(self):
        series = self._item(notes='10 минут')
        self.assertEqual(series.pack_id, self.pack.pk)
        self.assertEqual(series.user, self.user)
        self.assertEqual(series.title, 'Зарядка')
        self.assertEqual(series.notes, '10 минут')
        self.assertEqual(series.due_time, time(8, 0))
        self.assertEqual(series.recurrence, 'daily')
        self.assertEqual(series.start_date, self.today)
        dates = list(series.occurrences.order_by('date').values_list('date', flat=True))
        self.assertEqual(dates[0], self.today)
        self.assertEqual(dates[-1], self.today + timedelta(days=90))
        self.assertEqual(len(dates), 91)
        for occurrence in series.occurrences.all():
            self.assertEqual(occurrence.user, self.user)
            self.assertEqual(occurrence.title, 'Зарядка')

    def test_create_pack_item_future_start_and_weekdays(self):
        # Пачка по будням, первый день — суббота 9 января
        pack = services.create_pack(
            self.user, 'Работа', TaskSeries.Recurrence.WEEKDAYS, date(2027, 1, 9), self.now
        )
        series = self._item(pack=pack, title='Планёрка', due_time=time(9, 30))
        self.assertEqual(series.start_date, date(2027, 1, 9))
        self.assertEqual(series.recurrence, 'weekdays')
        dates = list(series.occurrences.order_by('date').values_list('date', flat=True))
        self.assertTrue(dates)
        self.assertEqual(dates[0], date(2027, 1, 11))  # понедельник
        self.assertTrue(all(d.weekday() < 5 for d in dates))
        self.assertFalse(series.occurrences.filter(date__lt=date(2027, 1, 11)).exists())

    def test_pack_to_dict_sorts_items_and_reports_next_dates(self):
        late = self._item(title='Душ', due_time=time(9, 0))
        anytime = self._item(title='Витамины', due_time=None)
        early = self._item(title='Зарядка', due_time=time(8, 0), notes='10 минут', priority='high')
        data = services.pack_to_dict(self.pack, self.now)
        self.assertEqual(data['id'], self.pack.pk)
        self.assertEqual(data['name'], 'Утренняя рутина')
        self.assertEqual(data['recurrence'], 'daily')
        self.assertEqual(data['recurrence_label'], 'Каждый день')
        self.assertEqual(data['start_date'], '2027-01-05')
        self.assertEqual(data['task_count'], 3)
        self.assertEqual(
            [item['id'] for item in data['items']],
            [early.pk, late.pk, anytime.pk],
        )
        first = data['items'][0]
        self.assertEqual(first['title'], 'Зарядка')
        self.assertEqual(first['time'], '08:00')
        self.assertFalse(first['is_all_day'])
        self.assertEqual(first['priority'], 'high')
        self.assertEqual(first['notes'], '10 минут')
        self.assertEqual(first['remind_label'], services.format_remind_label(15))
        self.assertEqual(first['repeat_label'], services.format_repeat_label(10))
        self.assertEqual(first['next_date'], '2027-01-05')
        self.assertEqual(first['recurrence_label'], 'Каждый день')
        self.assertEqual(first['pack_id'], self.pack.pk)
        all_day = data['items'][2]
        self.assertIsNone(all_day['time'])
        self.assertTrue(all_day['is_all_day'])
        self.assertEqual(all_day['next_date'], '2027-01-05')

    def test_pack_to_dict_future_start_next_date(self):
        pack = services.create_pack(
            self.user, 'Будущее', TaskSeries.Recurrence.WEEKLY, date(2027, 1, 12), self.now
        )
        self._item(pack=pack, title='Разбор недели')
        data = services.pack_to_dict(pack, self.now)
        self.assertEqual(data['items'][0]['next_date'], '2027-01-12')
        self.assertEqual(data['start_date'], '2027-01-12')

    def test_update_pack_reschedules_all_items_and_keeps_done_and_started(self):
        first = self._item(title='Зарядка')
        second = self._item(title='Душ', due_time=time(8, 20))
        done_occ = first.occurrences.get(date=self.today)
        services.apply_status(done_occ, Task.Status.DONE, self.now)
        started_occ = second.occurrences.get(date=date(2027, 1, 7))
        services.apply_status(started_occ, Task.Status.IN_PROGRESS, self.now)

        pack, schedule_changed = services.update_pack(
            self.pack,
            name='Утренние дела',
            recurrence=TaskSeries.Recurrence.WEEKLY,
            start_date=date(2027, 1, 6),
            now=self.now,
        )
        self.assertTrue(schedule_changed)
        self.assertEqual(pack.name, 'Утренние дела')
        self.pack.refresh_from_db()
        self.assertEqual(self.pack.recurrence, 'weekly')
        self.assertEqual(self.pack.start_date, date(2027, 1, 6))
        first.refresh_from_db()
        second.refresh_from_db()
        for series in (first, second):
            self.assertEqual(series.recurrence, 'weekly')
            self.assertEqual(series.start_date, date(2027, 1, 6))

        first_dates = set(first.occurrences.values_list('date', flat=True))
        self.assertIn(self.today, first_dates)  # выполненное осталось
        self.assertIn(date(2027, 1, 6), first_dates)
        self.assertIn(date(2027, 1, 13), first_dates)
        self.assertNotIn(date(2027, 1, 7), first_dates)
        done_occ.refresh_from_db()
        self.assertEqual(done_occ.status, Task.Status.DONE)
        self.assertTrue(all(
            (d - date(2027, 1, 6)).days % 7 == 0
            for d in first_dates if d >= date(2027, 1, 6)
        ))

        second_dates = set(second.occurrences.values_list('date', flat=True))
        self.assertIn(date(2027, 1, 6), second_dates)
        self.assertIn(date(2027, 1, 7), second_dates)  # начатое не удаляем
        started_occ.refresh_from_db()
        self.assertEqual(started_occ.status, Task.Status.IN_PROGRESS)
        self.assertEqual(second.occurrences.get(date=date(2027, 1, 6)).status, Task.Status.PLANNED)

    def test_update_pack_name_only_does_not_reschedule(self):
        series = self._item()
        before = list(series.occurrences.order_by('date').values_list('pk', 'date'))
        pack, schedule_changed = services.update_pack(self.pack, name='Утро', now=self.now)
        self.assertFalse(schedule_changed)
        self.assertEqual(pack.name, 'Утро')
        self.assertEqual(
            list(series.occurrences.order_by('date').values_list('pk', 'date')),
            before,
        )

    def test_update_pack_item_changes_only_its_series(self):
        first = self._item(title='Зарядка')
        second = self._item(title='Душ', due_time=time(8, 20))
        second_future = second.occurrences.get(date=date(2027, 1, 7))

        updated, time_changed = services.update_pack_item(first, self._cleaned(
            title='Утренняя зарядка',
            notes='15 минут',
            due_time=time(9, 0),
            priority=Task.Priority.HIGH,
            remind_before=30,
            repeat_interval=15,
        ), self.now)
        self.assertTrue(time_changed)
        self.assertEqual(updated.pk, first.pk)
        first.refresh_from_db()
        self.assertEqual(first.title, 'Утренняя зарядка')
        self.assertEqual(first.notes, '15 минут')
        self.assertEqual(first.due_time, time(9, 0))
        self.assertEqual(first.priority, Task.Priority.HIGH)
        self.assertEqual(first.remind_before, 30)
        self.assertEqual(first.repeat_interval, 15)
        future = first.occurrences.get(date=date(2027, 1, 7))
        self.assertEqual(future.title, 'Утренняя зарядка')
        self.assertEqual(future.due_time, time(9, 0))
        self.assertEqual(future.remind_before, 30)
        self.assertEqual(future.repeat_interval, 15)
        self.assertEqual(future.priority, Task.Priority.HIGH)

        second.refresh_from_db()
        self.assertEqual(second.title, 'Душ')
        self.assertEqual(second.due_time, time(8, 20))
        second_future.refresh_from_db()
        self.assertEqual(second_future.title, 'Душ')
        self.assertEqual(second_future.due_time, time(8, 20))

        _, title_only_changed = services.update_pack_item(first, {'title': 'Зарядка'}, self.now)
        self.assertFalse(title_only_changed)
        first.refresh_from_db()
        self.assertEqual(first.title, 'Зарядка')

    def test_pack_occurrence_edit_recurrence_is_shared_by_pack(self):
        first = self._item(title='Зарядка')
        second = self._item(title='Душ', due_time=time(8, 20))
        occurrence = first.occurrences.get(date=self.today)
        cleaned = self._cleaned(
            title='Зарядка',
            date=date(2027, 1, 6),
            recurrence=TaskSeries.Recurrence.WEEKLY,
        )
        result, rescheduled = services.update_series_occurrence(occurrence, cleaned, self.now)
        self.assertTrue(rescheduled)
        self.assertIsNotNone(result)
        self.assertEqual(result.series_id, first.pk)
        self.assertEqual(result.date, date(2027, 1, 6))
        self.pack.refresh_from_db()
        self.assertEqual(self.pack.recurrence, 'weekly')
        self.assertEqual(self.pack.start_date, date(2027, 1, 6))
        first.refresh_from_db()
        second.refresh_from_db()
        self.assertEqual(first.recurrence, 'weekly')
        self.assertEqual(first.start_date, date(2027, 1, 6))
        self.assertEqual(second.recurrence, 'weekly')
        self.assertEqual(second.start_date, date(2027, 1, 6))
        self.assertEqual(second.title, 'Душ')
        first_dates = set(first.occurrences.values_list('date', flat=True))
        self.assertEqual(
            {d for d in first_dates if d >= date(2027, 1, 6)},
            {d for d in first_dates if d >= date(2027, 1, 6) and (d - date(2027, 1, 6)).days % 7 == 0},
        )
        self.assertNotIn(date(2027, 1, 7), first_dates)
        second_dates = set(second.occurrences.values_list('date', flat=True))
        self.assertIn(date(2027, 1, 6), second_dates)
        self.assertNotIn(date(2027, 1, 7), second_dates)

    def test_pack_occurrence_edit_fields_only_this_item(self):
        first = self._item(title='Зарядка')
        second = self._item(title='Душ', due_time=time(8, 20))
        occurrence = first.occurrences.get(date=self.today)
        cleaned = self._cleaned(
            title='Другое задание',
            notes='только это',
            date=self.today,
            due_time=time(9, 0),
            priority=Task.Priority.LOW,
            remind_before=30,
            repeat_interval=15,
            recurrence=TaskSeries.Recurrence.DAILY,
        )
        result, rescheduled = services.update_series_occurrence(occurrence, cleaned, self.now)
        self.assertEqual(result.pk, occurrence.pk)
        self.assertTrue(rescheduled)
        first.refresh_from_db()
        second.refresh_from_db()
        self.assertEqual(first.title, 'Другое задание')
        self.assertEqual(first.notes, 'только это')
        self.assertEqual(first.due_time, time(9, 0))
        self.assertEqual(first.priority, Task.Priority.LOW)
        self.assertEqual(second.title, 'Душ')
        self.assertEqual(second.notes, '')
        self.assertEqual(second.due_time, time(8, 20))
        future = first.occurrences.get(date=date(2027, 1, 7))
        self.assertEqual(future.title, 'Другое задание')
        self.assertEqual(future.due_time, time(9, 0))
        second_future = second.occurrences.get(date=date(2027, 1, 7))
        self.assertEqual(second_future.title, 'Душ')
        self.assertEqual(second_future.due_time, time(8, 20))
        self.pack.refresh_from_db()
        self.assertEqual(self.pack.start_date, self.today)
        self.assertEqual(self.pack.recurrence, 'daily')

    def test_pack_occurrence_none_removes_only_item_and_keeps_its_date(self):
        # Первый день пачки раньше, чем реальное вхождение, которое редактируем
        pack = services.create_pack(
            self.user, 'Привычки', TaskSeries.Recurrence.DAILY, date(2027, 1, 1), self.now
        )
        first = self._item(pack=pack, title='Вода')
        second = self._item(pack=pack, title='Прогулка', due_time=time(18, 0))
        occurrence = first.occurrences.get(date=date(2027, 1, 7))
        cleaned = self._cleaned(title='Вода', date=date(2027, 1, 1), recurrence='none')
        result, _ = services.update_series_occurrence(occurrence, cleaned, self.now)
        self.assertIsNone(result.series_id)
        self.assertEqual(result.date, date(2027, 1, 7))  # дата вхождения не сдвинулась
        self.assertFalse(TaskSeries.objects.filter(pk=first.pk).exists())
        self.assertTrue(TaskSeries.objects.filter(pk=second.pk, pack=pack).exists())
        self.assertTrue(TaskPack.objects.filter(pk=pack.pk).exists())
        self.assertEqual(pack.series.count(), 1)
        self.assertEqual(second.occurrences.filter(date=date(2027, 1, 7)).count(), 1)

    def test_pack_occurrence_none_removes_item_from_simple_pack(self):
        first = self._item(title='Зарядка')
        second = self._item(title='Душ', due_time=time(8, 20))
        occurrence = first.occurrences.get(date=self.today)
        result, _ = services.update_series_occurrence(occurrence, self._cleaned(
            title='Зарядка', date=self.today, recurrence='none',
        ), self.now)
        self.assertIsNone(result.series_id)
        self.assertEqual(result.date, self.today)
        self.assertEqual(services.task_to_dict(result, self.now)['recurrence'], 'none')
        self.assertFalse(TaskSeries.objects.filter(pk=first.pk).exists())
        self.assertTrue(TaskSeries.objects.filter(pk=second.pk, pack=self.pack).exists())
        self.assertEqual(self.pack.series.count(), 1)

    def test_standalone_series_to_dict_finds_nearest_occurrence(self):
        series = TaskSeries.objects.create(
            user=self.user, title='Отчёт', recurrence='daily',
            start_date=date(2027, 1, 5), due_time=time(9, 0),
        )
        services.materialize_series(series, self.now)
        data = services.standalone_series_to_dict(series, self.now)
        self.assertEqual(data['id'], series.pk)
        self.assertEqual(data['title'], 'Отчёт')
        self.assertEqual(data['time'], '09:00')
        self.assertFalse(data['is_all_day'])
        self.assertEqual(data['recurrence'], 'daily')
        self.assertEqual(data['recurrence_label'], 'Каждый день')
        self.assertEqual(data['start_date'], '2027-01-05')
        self.assertEqual(data['next_date'], '2027-01-05')
        self.assertIsNotNone(data['task'])
        self.assertEqual(data['task']['series_id'], series.pk)
        self.assertIsNone(data['task']['pack_id'])

    def test_standalone_series_to_dict_far_future_weekday_series(self):
        # Ищем субботу не раньше чем через 95 дней; серия по будням начнётся
        # с понедельника, который дальше обычного горизонта материализации.
        saturday = self.today + timedelta(days=95)
        while saturday.weekday() != 5:
            saturday += timedelta(days=1)
        series = TaskSeries.objects.create(
            user=self.user, title='Далёкая планёрка', recurrence='weekdays',
            start_date=saturday, due_time=time(10, 0),
        )
        data = services.standalone_series_to_dict(series, self.now)
        monday = saturday + timedelta(days=2)
        self.assertEqual(data['next_date'], monday.isoformat())
        self.assertIsNotNone(data['task'])
        self.assertEqual(data['task']['date'], monday.isoformat())
        self.assertFalse(series.occurrences.filter(date=saturday).exists())

    def test_delete_pack_counts_and_cascades(self):
        first = self._item(title='Зарядка')
        second = self._item(title='Душ', due_time=time(8, 20))
        total = Task.objects.filter(series__in=[first, second]).count()
        self.assertEqual(total, 182)
        deleted = services.delete_pack(self.pack)
        self.assertEqual(deleted, total)
        self.assertFalse(TaskPack.objects.filter(pk=self.pack.pk).exists())
        self.assertEqual(TaskSeries.objects.filter(pack_id=self.pack.pk).count(), 0)
        self.assertEqual(Task.objects.filter(user=self.user).count(), 0)


class PackApiTests(ApiTestCase):
    def _create_pack(self, **overrides):
        today = timezone.localdate()
        payload = {
            'name': 'Утренняя рутина',
            'recurrence': 'daily',
            'start_date': today.isoformat(),
        }
        payload.update(overrides)
        response = self.post_json(reverse('api_packs'), payload)
        self.assertEqual(response.status_code, 201, response.content)
        return response.json()['pack']

    def _add_item(self, pack_id, **overrides):
        payload = {
            'title': 'Зарядка',
            'notes': '',
            'time': '08:00',
            'priority': 'normal',
            'remind_before': 15,
            'repeat_interval': 10,
        }
        payload.update(overrides)
        response = self.post_json(reverse('api_pack_items', args=[pack_id]), payload)
        self.assertEqual(response.status_code, 201, response.content)
        return response.json()

    def test_create_pack_validation(self):
        today = timezone.localdate()
        response = self.post_json(reverse('api_packs'), {
            'name': '', 'recurrence': 'daily', 'start_date': today.isoformat(),
        })
        self.assertEqual(response.status_code, 400)
        self.assertIn('name', response.json()['errors'])

        response = self.post_json(reverse('api_packs'), {
            'name': 'Я' * 121, 'recurrence': 'daily', 'start_date': today.isoformat(),
        })
        self.assertEqual(response.status_code, 400)
        self.assertIn('name', response.json()['errors'])

        for bad_recurrence in ('yearly', 'none', ''):
            response = self.post_json(reverse('api_packs'), {
                'name': 'Пачка', 'recurrence': bad_recurrence, 'start_date': today.isoformat(),
            })
            self.assertEqual(response.status_code, 400)
            self.assertIn('recurrence', response.json()['errors'])

        response = self.post_json(reverse('api_packs'), {
            'name': 'Пачка', 'recurrence': 'daily', 'start_date': 'not-a-date',
        })
        self.assertEqual(response.status_code, 400)
        self.assertIn('start_date', response.json()['errors'])

        response = self.post_json(reverse('api_packs'), {
            'name': '  Утренняя рутина  ', 'recurrence': 'weekdays', 'start_date': today.isoformat(),
        })
        self.assertEqual(response.status_code, 201)
        pack = response.json()['pack']
        self.assertEqual(pack['name'], 'Утренняя рутина')
        self.assertEqual(pack['recurrence'], 'weekdays')
        self.assertEqual(pack['recurrence_label'], 'По будням')
        self.assertEqual(pack['start_date'], today.isoformat())
        self.assertEqual(pack['task_count'], 0)
        self.assertEqual(pack['items'], [])
        self.assertEqual(TaskPack.objects.count(), 1)
        self.assertEqual(TaskPack.objects.get().user, self.user)

    def test_add_items_list_and_pack_task_fields(self):
        today = timezone.localdate()
        pack = self._create_pack()
        first = self._add_item(pack['id'], title='Зарядка', time='09:00', notes='10 минут')
        self.assertEqual(first['item']['title'], 'Зарядка')
        self.assertEqual(first['item']['time'], '09:00')
        self.assertEqual(first['item']['next_date'], today.isoformat())
        self.assertEqual(first['item']['pack_id'], pack['id'])
        self.assertEqual(first['pack']['task_count'], 1)
        self.assertEqual(len(first['pack']['items']), 1)

        second = self._add_item(
            pack['id'], title='Витамины', time=None,
            date='2030-01-01', recurrence='weekly',  # эти поля игнорируются у задания пачки
        )
        self.assertIsNone(second['item']['time'])
        self.assertTrue(second['item']['is_all_day'])
        self.assertEqual(second['item']['recurrence'], 'daily')
        self.assertEqual(second['item']['start_date'], today.isoformat())
        self.assertEqual(
            [item['title'] for item in second['pack']['items']],
            ['Зарядка', 'Витамины'],
        )
        self.assertEqual(second['pack']['task_count'], 2)

        response = self.client.get(reverse('api_packs'))
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(len(data['packs']), 1)
        self.assertEqual(data['packs'][0]['id'], pack['id'])
        self.assertEqual(data['standalone'], [])

        response = self.client.get(reverse('api_tasks'), {
            'start': today.isoformat(), 'end': today.isoformat(),
        })
        self.assertEqual(response.status_code, 200)
        tasks = response.json()['tasks']
        self.assertEqual(len(tasks), 2)
        self.assertEqual({t['pack_id'] for t in tasks}, {pack['id']})
        self.assertEqual({t['pack_name'] for t in tasks}, {'Утренняя рутина'})
        self.assertEqual({t['series_id'] for t in tasks}, {first['item']['id'], second['item']['id']})
        self.assertTrue(all(t['recurrence'] == 'daily' for t in tasks))

    def test_update_pack_item_changes_only_it(self):
        today = timezone.localdate()
        pack = self._create_pack()
        first = self._add_item(pack['id'], title='Зарядка', time='08:00')['item']
        second = self._add_item(pack['id'], title='Душ', time='08:20')['item']

        response = self.patch_json(reverse('api_pack_item_detail', args=[first['id']]), {
            'title': 'Утренняя зарядка',
            'notes': '15 минут',
            'time': '09:00',
            'priority': 'high',
            'remind_before': 30,
            'repeat_interval': 15,
            'date': '2031-05-05',
            'recurrence': 'weekly',
        })
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data['item']['id'], first['id'])
        self.assertEqual(data['item']['title'], 'Утренняя зарядка')
        self.assertEqual(data['item']['time'], '09:00')
        self.assertEqual(data['item']['priority'], 'high')
        self.assertEqual(data['item']['start_date'], today.isoformat())
        self.assertEqual(data['item']['recurrence'], 'daily')
        self.assertTrue(data['rescheduled'])
        pack_db = TaskPack.objects.get(pk=pack['id'])
        self.assertEqual(pack_db.recurrence, 'daily')
        self.assertEqual(pack_db.start_date, today)
        titles = {item['id']: item['title'] for item in data['pack']['items']}
        self.assertEqual(titles[first['id']], 'Утренняя зарядка')
        self.assertEqual(titles[second['id']], 'Душ')
        first_occ = Task.objects.get(series_id=first['id'], date=today)
        self.assertEqual(first_occ.title, 'Утренняя зарядка')
        self.assertEqual(first_occ.due_time, time(9, 0))
        second_occ = Task.objects.get(series_id=second['id'], date=today)
        self.assertEqual(second_occ.title, 'Душ')
        self.assertEqual(second_occ.due_time, time(8, 20))

        # Изменение только названия не пересчитывает время
        response = self.patch_json(reverse('api_pack_item_detail', args=[second['id']]), {
            'title': 'Душ утром',
        })
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.json()['rescheduled'])
        self.assertEqual(response.json()['item']['title'], 'Душ утром')

        response = self.patch_json(reverse('api_pack_item_detail', args=[second['id']]), {
            'title': '',
        })
        self.assertEqual(response.status_code, 400)
        self.assertIn('title', response.json()['errors'])

    def test_update_pack_reschedules_items(self):
        today = timezone.localdate()
        tomorrow = today + timedelta(days=1)
        pack = self._create_pack()
        first = self._add_item(pack['id'], title='Зарядка')['item']
        second = self._add_item(pack['id'], title='Душ', time='08:20')['item']

        response = self.patch_json(reverse('api_pack_detail', args=[pack['id']]), {
            'name': 'Утренние дела',
            'recurrence': 'weekly',
            'start_date': tomorrow.isoformat(),
        })
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data['rescheduled'])
        self.assertEqual(data['pack']['name'], 'Утренние дела')
        self.assertEqual(data['pack']['recurrence'], 'weekly')
        self.assertEqual(data['pack']['recurrence_label'], 'Каждую неделю')
        self.assertEqual(data['pack']['start_date'], tomorrow.isoformat())
        for item in data['pack']['items']:
            self.assertEqual(item['next_date'], tomorrow.isoformat())
        for pk in (first['id'], second['id']):
            series = TaskSeries.objects.get(pk=pk)
            self.assertEqual(series.recurrence, 'weekly')
            self.assertEqual(series.start_date, tomorrow)
            dates = set(series.occurrences.values_list('date', flat=True))
            self.assertIn(tomorrow, dates)
            self.assertIn(tomorrow + timedelta(days=7), dates)
            self.assertNotIn(today, dates)
            self.assertTrue(all(
                (d - tomorrow).days % 7 == 0 for d in dates if d >= tomorrow
            ))

        response = self.patch_json(reverse('api_pack_detail', args=[pack['id']]), {
            'name': 'Утро',
        })
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.json()['rescheduled'])
        self.assertEqual(response.json()['pack']['name'], 'Утро')

        response = self.patch_json(reverse('api_pack_detail', args=[pack['id']]), {
            'recurrence': 'yearly',
        })
        self.assertEqual(response.status_code, 400)
        self.assertIn('recurrence', response.json()['errors'])

    def test_pack_occurrence_edited_through_task_api(self):
        today = timezone.localdate()
        pack = self._create_pack()
        first = self._add_item(pack['id'], title='Зарядка', time='08:00')['item']
        second = self._add_item(pack['id'], title='Душ', time='08:20')['item']
        first_occ = Task.objects.get(series_id=first['id'], date=today)

        # Общее расписание пачки: меняем повторение и первый день
        next_day = today + timedelta(days=1)
        response = self.patch_json(reverse('api_task_detail', args=[first_occ.pk]), {
            'title': 'Зарядка',
            'notes': '',
            'date': next_day.isoformat(),
            'time': '08:00',
            'priority': 'normal',
            'remind_before': 15,
            'repeat_interval': 10,
            'recurrence': 'weekly',
        })
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data['rescheduled'])
        self.assertEqual(data['task']['date'], next_day.isoformat())
        self.assertEqual(data['task']['recurrence'], 'weekly')
        self.assertEqual(data['task']['pack_id'], pack['id'])
        self.assertEqual(data['task']['pack_name'], 'Утренняя рутина')
        pack_db = TaskPack.objects.get(pk=pack['id'])
        self.assertEqual(pack_db.recurrence, 'weekly')
        self.assertEqual(pack_db.start_date, next_day)
        second_series = TaskSeries.objects.get(pk=second['id'])
        self.assertEqual(second_series.recurrence, 'weekly')
        self.assertEqual(second_series.start_date, next_day)
        self.assertNotIn(today, set(second_series.occurrences.values_list('date', flat=True)))

        # Остальные поля меняются только у этого задания
        response = self.patch_json(reverse('api_task_detail', args=[data['task']['id']]), {
            'title': 'Только это задание',
            'notes': 'детали',
            'date': next_day.isoformat(),
            'time': '08:30',
            'priority': 'normal',
            'remind_before': 15,
            'repeat_interval': 10,
            'recurrence': 'weekly',
        })
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data['task']['title'], 'Только это задание')
        self.assertEqual(TaskSeries.objects.get(pk=first['id']).title, 'Только это задание')
        self.assertEqual(TaskSeries.objects.get(pk=second['id']).title, 'Душ')
        self.assertEqual(
            Task.objects.get(series_id=second['id'], date=next_day).title, 'Душ'
        )

        # «Не повторяется» убирает из пачки только это задание
        response = self.patch_json(reverse('api_task_detail', args=[data['task']['id']]), {
            'title': 'Только это задание',
            'date': next_day.isoformat(),
            'time': '08:30',
            'recurrence': 'none',
        })
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertIsNone(data['task']['series_id'])
        self.assertEqual(data['task']['recurrence'], 'none')
        self.assertIsNone(data['task']['pack_id'])
        self.assertEqual(data['task']['date'], next_day.isoformat())
        self.assertTrue(TaskPack.objects.filter(pk=pack['id']).exists())
        self.assertTrue(TaskSeries.objects.filter(pk=second['id'], pack_id=pack['id']).exists())
        self.assertFalse(TaskSeries.objects.filter(pk=first['id']).exists())

    def test_delete_pack_and_foreign_access(self):
        today = timezone.localdate()
        pack = self._create_pack()
        first = self._add_item(pack['id'], title='Зарядка')['item']
        second = self._add_item(pack['id'], title='Душ', time='08:20')['item']
        total_tasks = Task.objects.filter(series__pack_id=pack['id']).count()
        self.assertEqual(total_tasks, 182)

        # Чужой пользователь не видит пачку и её задания
        other_client = Client()
        other_client.force_login(self.other)
        self.assertEqual(
            other_client.get(reverse('api_pack_detail', args=[pack['id']])).status_code, 404
        )
        self.assertEqual(
            other_client.get(reverse('api_packs')).json()['packs'],
            [],
        )
        response = other_client.post(
            reverse('api_pack_items', args=[pack['id']]),
            data=json.dumps({'title': 'Взлом', 'time': '10:00'}),
            content_type='application/json',
        )
        self.assertEqual(response.status_code, 404)
        response = other_client.patch(
            reverse('api_pack_item_detail', args=[first['id']]),
            data=json.dumps({'title': 'Взлом'}),
            content_type='application/json',
        )
        self.assertEqual(response.status_code, 404)
        self.assertEqual(other_client.delete(reverse('api_pack_item_detail', args=[first['id']])).status_code, 404)
        self.assertEqual(other_client.delete(reverse('api_pack_detail', args=[pack['id']])).status_code, 404)
        self.assertTrue(TaskPack.objects.filter(pk=pack['id']).exists())

        # Отдельный повторяющийся план виден в разделе «Отдельные»
        standalone_resp = self.post_json(reverse('api_tasks'), {
            'title': 'Отдельный план',
            'date': today.isoformat(),
            'time': '11:00',
            'recurrence': 'daily',
        })
        self.assertEqual(standalone_resp.status_code, 201)
        listing = self.client.get(reverse('api_packs')).json()
        self.assertEqual([p['id'] for p in listing['packs']], [pack['id']])
        self.assertEqual(len(listing['standalone']), 1)
        self.assertEqual(listing['standalone'][0]['title'], 'Отдельный план')
        self.assertEqual(listing['standalone'][0]['next_date'], today.isoformat())
        self.assertIsNotNone(listing['standalone'][0]['task'])

        standalone_series_id = standalone_resp.json()['task']['series_id']
        # Его нельзя удалить/изменить через API заданий пачки
        response = self.client.patch(
            reverse('api_pack_item_detail', args=[standalone_series_id]),
            data=json.dumps({'title': 'Нельзя'}),
            content_type='application/json',
        )
        self.assertEqual(response.status_code, 404)
        self.assertEqual(
            self.client.delete(reverse('api_pack_item_detail', args=[standalone_series_id])).status_code,
            404,
        )

        response = self.client.delete(reverse('api_pack_detail', args=[pack['id']]))
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data['deleted'], pack['id'])
        self.assertEqual(data['deleted_series'], 2)
        self.assertEqual(data['deleted_count'], total_tasks)
        self.assertFalse(TaskPack.objects.filter(pk=pack['id']).exists())
        self.assertFalse(TaskSeries.objects.filter(pk__in=[first['id'], second['id']]).exists())
        self.assertEqual(Task.objects.filter(series_id__in=[first['id'], second['id']]).count(), 0)
        self.assertTrue(TaskSeries.objects.filter(pk=standalone_series_id).exists())

        # После удаления заданий пачки отдельный план на месте
        listing = self.client.get(reverse('api_packs')).json()
        self.assertEqual(listing['packs'], [])
        self.assertEqual(len(listing['standalone']), 1)


# ===========================================================================
# Push API, лента, действия из уведомлений
# ===========================================================================

class PushApiTests(ApiTestCase):
    def setUp(self):
        super().setUp()
        self.subscription = {
            'endpoint': 'https://fcm.googleapis.com/fcm/send/abc123',
            'keys': {'p256dh': 'p256dh-key-value', 'auth': 'auth-key-value'},
        }

    def test_push_key(self):
        response = self.client.get(reverse('api_push_key'))
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data['public_key'], push.get_public_key())
        if push.PUSH_AVAILABLE:
            self.assertTrue(data['supported'])
            self.assertEqual(len(data['public_key']), 87)

    def test_subscribe_and_resubscribe(self):
        response = self.post_json(reverse('api_push_subscribe'), {
            'subscription': self.subscription,
            'user_agent': 'TestBrowser/1.0',
        })
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data['subscribed'])
        self.assertEqual(data['subscriptions'], 1)
        sub = PushSubscription.objects.get()
        self.assertEqual(sub.user, self.user)
        self.assertEqual(sub.endpoint, self.subscription['endpoint'])
        self.assertEqual(sub.p256dh, 'p256dh-key-value')
        self.assertEqual(sub.auth, 'auth-key-value')
        self.assertEqual(sub.user_agent, 'TestBrowser/1.0')
        self.assertTrue(sub.active)

        # Повторная подписка с тем же endpoint обновляет запись
        response = self.post_json(reverse('api_push_subscribe'), {
            'endpoint': self.subscription['endpoint'],
            'keys': {'p256dh': 'new-p256dh', 'auth': 'new-auth'},
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(PushSubscription.objects.count(), 1)
        sub.refresh_from_db()
        self.assertEqual(sub.p256dh, 'new-p256dh')
        self.assertEqual(sub.auth, 'new-auth')

    def test_subscribe_validation(self):
        url = reverse('api_push_subscribe')
        self.assertEqual(self.post_json(url, {'subscription': {'endpoint': 'ftp://bad', 'keys': self.subscription['keys']}}).status_code, 400)
        self.assertEqual(self.post_json(url, {'subscription': {'endpoint': 'https://ok.example/1', 'keys': {}}}).status_code, 400)
        self.assertEqual(self.post_json(url, {'subscription': {'endpoint': 'https://ok.example/1'}}).status_code, 400)
        self.assertEqual(self.post_json(url, {'subscription': {'endpoint': 'https://' + 'a' * 2001, 'keys': self.subscription['keys']}}).status_code, 400)
        self.assertEqual(PushSubscription.objects.count(), 0)

    def test_subscribe_accepts_localhost_endpoint(self):
        payload = {
            'endpoint': 'http://localhost:9000/push/1',
            'keys': {'p256dh': 'k', 'auth': 'a'},
        }
        response = self.post_json(reverse('api_push_subscribe'), payload)
        self.assertEqual(response.status_code, 200)

    def test_unsubscribe_by_endpoint(self):
        self.post_json(reverse('api_push_subscribe'), {'subscription': self.subscription})
        other_ep = dict(self.subscription, endpoint='https://fcm.googleapis.com/fcm/send/other')
        self.post_json(reverse('api_push_subscribe'), {'subscription': other_ep})
        self.assertEqual(PushSubscription.objects.filter(user=self.user).count(), 2)

        response = self.post_json(reverse('api_push_unsubscribe'), {'endpoint': self.subscription['endpoint']})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['subscriptions'], 1)
        self.assertEqual(PushSubscription.objects.filter(user=self.user).count(), 1)

    def test_unsubscribe_all_without_endpoint(self):
        self.post_json(reverse('api_push_subscribe'), {'subscription': self.subscription})
        foreign = make_subscription(self.other, endpoint='https://push.example.com/send/foreign')
        response = self.post_json(reverse('api_push_unsubscribe'), {})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['subscriptions'], 0)
        self.assertFalse(PushSubscription.objects.filter(user=self.user).exists())
        self.assertTrue(PushSubscription.objects.filter(pk=foreign.pk).exists())

    def test_unsubscribe_does_not_touch_foreign_endpoint(self):
        foreign = make_subscription(self.other, endpoint='https://push.example.com/send/foreign')
        response = self.post_json(reverse('api_push_unsubscribe'), {'endpoint': foreign.endpoint})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['deleted'], 0)
        self.assertTrue(PushSubscription.objects.filter(pk=foreign.pk).exists())

    @patch('daybook.push.send_web_push', return_value=PUSH_OK)
    def test_push_test_with_subscription(self, mock_push):
        self.post_json(reverse('api_push_subscribe'), {'subscription': self.subscription})
        response = self.post_json(reverse('api_push_test'), {})
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data['delivered'])
        self.assertEqual(data['total'], 1)
        self.assertEqual(data['delivered_count'], 1)
        self.assertEqual(data['log']['kind'], 'test')
        log = NotificationLog.objects.get()
        self.assertEqual(log.kind, NotificationLog.Kind.TEST)
        self.assertTrue(log.push_sent)
        mock_push.assert_called_once()

    @patch('daybook.push.send_web_push', return_value=PUSH_OK)
    def test_push_test_without_subscription(self, mock_push):
        response = self.post_json(reverse('api_push_test'), {})
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertFalse(data['delivered'])
        self.assertEqual(data['total'], 0)
        mock_push.assert_not_called()

    def test_feed_returns_new_logs_and_excludes_test(self):
        task = self.create_task()
        log1 = NotificationLog.objects.create(user=self.user, task=task, kind='due', title='Раз', body='Тело')
        NotificationLog.objects.create(user=self.user, kind='test', title='Тест')
        log3 = NotificationLog.objects.create(user=self.user, task=task, kind='repeat', title='Два', body='')
        NotificationLog.objects.create(user=self.other, kind='due', title='Чужая')
        response = self.client.get(reverse('api_feed'))
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual([l['id'] for l in data['logs']], [log1.pk, log3.pk])
        self.assertEqual(data['latest_id'], log3.pk)
        self.assertEqual(data['logs'][0]['url'], f'/day/{task.date.isoformat()}/?task={task.pk}')
        self.assertEqual(data['logs'][0]['kind'], 'due')
        self.assertEqual(data['logs'][0]['body'], 'Тело')

        response = self.client.get(reverse('api_feed'), {'after': log1.pk})
        data = response.json()
        self.assertEqual([l['id'] for l in data['logs']], [log3.pk])

        response = self.client.get(reverse('api_feed'), {'after': 'abc'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.json()['logs']), 2)

        response = self.client.get(reverse('api_feed'), {'after': log3.pk})
        self.assertEqual(response.json()['logs'], [])
        self.assertEqual(response.json()['latest_id'], log3.pk)

    def test_feed_empty(self):
        data = self.client.get(reverse('api_feed')).json()
        self.assertEqual(data['logs'], [])
        self.assertEqual(data['latest_id'], 0)


class PushActionTests(ApiTestCase):
    def setUp(self):
        super().setUp()
        self.anon = Client()
        self.token = str(self.profile.action_token)
        self.url = reverse('api_push_action')

    def test_start_action_with_token(self):
        task = self.create_task()
        response = self.post_json(self.url, {'token': self.token, 'task_id': task.pk, 'action': 'start'}, client=self.anon)
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data['ok'])
        self.assertEqual(data['task']['status'], 'in_progress')
        self.assertIsNotNone(data['task']['started_ts'])
        self.assertIn('взята в работу', data['message'])
        task.refresh_from_db()
        self.assertEqual(task.status, Task.Status.IN_PROGRESS)
        self.assertIsNone(task.next_notify_at)

    def test_start_is_idempotent(self):
        task = self.create_task()
        payload = {'token': self.token, 'task_id': task.pk, 'action': 'start'}
        self.post_json(self.url, payload, client=self.anon)
        response = self.post_json(self.url, payload, client=self.anon)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['message'], 'Задача уже в работе.')

    def test_done_action(self):
        task = self.create_task(status=Task.Status.IN_PROGRESS)
        response = self.post_json(self.url, {'token': self.token, 'task_id': task.pk, 'action': 'done'}, client=self.anon)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['task']['status'], 'done')
        task.refresh_from_db()
        self.assertIsNotNone(task.completed_at)
        # Повторное «Готово» не ломает
        response = self.post_json(self.url, {'token': self.token, 'task_id': task.pk, 'action': 'done'}, client=self.anon)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['message'], 'Задача уже выполнена.')

    def test_done_on_planned_task(self):
        task = self.create_task()
        response = self.post_json(self.url, {'token': self.token, 'task_id': task.pk, 'action': 'done'}, client=self.anon)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['task']['status'], 'done')

    def test_start_on_done_task(self):
        task = self.create_task(status=Task.Status.DONE)
        response = self.post_json(self.url, {'token': self.token, 'task_id': task.pk, 'action': 'start'}, client=self.anon)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['task']['status'], 'done')
        self.assertEqual(response.json()['message'], 'Задача уже выполнена.')

    def test_snooze_action(self):
        task = self.create_task()
        response = self.post_json(self.url, {'token': self.token, 'task_id': task.pk, 'action': 'snooze'}, client=self.anon)
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data['task']['notify_stage'], 'snoozed')
        self.assertEqual(data['message'], 'Напомним снова через 10 минут.')
        self.assertIsNotNone(data['snoozed_until'])
        task.refresh_from_db()
        self.assertAlmostEqual(
            (task.next_notify_at - timezone.now()).total_seconds(), 600, delta=10
        )

    def test_snooze_conflict_on_started_task(self):
        task = self.create_task(status=Task.Status.IN_PROGRESS)
        response = self.post_json(self.url, {'token': self.token, 'task_id': task.pk, 'action': 'snooze'}, client=self.anon)
        self.assertEqual(response.status_code, 409)
        self.assertFalse(response.json()['ok'])

    def test_invalid_token(self):
        task = self.create_task()
        response = self.post_json(self.url, {'token': '00000000-0000-0000-0000-000000000000', 'task_id': task.pk, 'action': 'start'}, client=self.anon)
        self.assertEqual(response.status_code, 403)
        response = self.post_json(self.url, {'token': 'not-a-uuid', 'task_id': task.pk, 'action': 'start'}, client=self.anon)
        self.assertEqual(response.status_code, 403)
        response = self.post_json(self.url, {'task_id': task.pk, 'action': 'start'}, client=self.anon)
        self.assertEqual(response.status_code, 403)
        task.refresh_from_db()
        self.assertEqual(task.status, Task.Status.PLANNED)

    def test_invalid_action_and_task(self):
        task = self.create_task()
        response = self.post_json(self.url, {'token': self.token, 'task_id': task.pk, 'action': 'delete'}, client=self.anon)
        self.assertEqual(response.status_code, 400)
        response = self.post_json(self.url, {'token': self.token, 'task_id': 'abc', 'action': 'start'}, client=self.anon)
        self.assertEqual(response.status_code, 400)
        response = self.post_json(self.url, {'token': self.token, 'task_id': 999999, 'action': 'start'}, client=self.anon)
        self.assertEqual(response.status_code, 404)

    def test_token_of_other_user_cannot_touch_foreign_task(self):
        # Токен принадлежит other, а задача — user: действие не должно сработать
        other_profile = services.get_profile(self.other)
        task = self.create_task()
        response = self.post_json(
            self.url,
            {'token': str(other_profile.action_token), 'task_id': task.pk, 'action': 'start'},
            client=self.anon,
        )
        self.assertEqual(response.status_code, 404)
        task.refresh_from_db()
        self.assertEqual(task.status, Task.Status.PLANNED)

    def test_get_not_allowed(self):
        response = self.anon.get(self.url)
        self.assertEqual(response.status_code, 405)

    def test_invalid_json(self):
        response = self.anon.post(self.url, data='oops', content_type='application/json')
        self.assertEqual(response.status_code, 400)


# ===========================================================================
# Страницы, формы, PWA
# ===========================================================================

class PublicPageTests(TestCase):
    def test_landing_anonymous(self):
        response = self.client.get(reverse('landing'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Мой день')
        self.assertNotContains(response, 'Notiific')
        self.assertContains(response, '/static/daybook/css/site.css')

    def test_landing_redirects_authenticated(self):
        user = make_user()
        self.client.force_login(user)
        response = self.client.get(reverse('landing'))
        self.assertRedirects(response, reverse('today'))

    def test_login_and_register_pages(self):
        self.assertEqual(self.client.get(reverse('login')).status_code, 200)
        self.assertEqual(self.client.get(reverse('register')).status_code, 200)
        self.assertEqual(self.client.get(reverse('offline')).status_code, 200)

    def test_login_by_username_and_email(self):
        user = make_user('anna', 'StrongPass123', email='anna@example.com')
        # По логину
        response = self.client.post(reverse('login'), {'username': 'anna', 'password': 'StrongPass123'})
        self.assertRedirects(response, reverse('today'))
        self.client.post(reverse('logout'))
        # По email, регистр не важен
        response = self.client.post(reverse('login'), {'username': 'ANNA@example.com', 'password': 'StrongPass123'})
        self.assertRedirects(response, reverse('today'))

    def test_login_wrong_password(self):
        make_user('anna', 'StrongPass123')
        response = self.client.post(reverse('login'), {'username': 'anna', 'password': 'wrong'})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Неверный логин или пароль')

    def test_login_next_redirect_safe(self):
        make_user('anna', 'StrongPass123')
        response = self.client.post(
            reverse('login') + '?next=/calendar/',
            {'username': 'anna', 'password': 'StrongPass123', 'next': '/calendar/'},
        )
        self.assertRedirects(response, '/calendar/')

    def test_login_next_redirect_ignores_external(self):
        make_user('anna', 'StrongPass123')
        response = self.client.post(
            reverse('login') + '?next=https://evil.example/steal',
            {'username': 'anna', 'password': 'StrongPass123', 'next': 'https://evil.example/steal'},
        )
        self.assertRedirects(response, reverse('today'))

    def test_register_creates_user_and_profile(self):
        response = self.client.post(reverse('register'), {
            'username': 'Новый',
            'email': 'new@example.com',
            'password1': 'VeryStrongPass9',
            'password2': 'VeryStrongPass9',
        })
        self.assertRedirects(response, reverse('today'))
        user = User.objects.get(username='Новый')
        self.assertEqual(user.email, 'new@example.com')
        self.assertTrue(user.check_password('VeryStrongPass9'))
        self.assertTrue(Profile.objects.filter(user=user).exists())
        # Пользователь сразу вошёл
        self.assertEqual(self.client.get(reverse('today')).status_code, 200)

    def test_register_validation(self):
        make_user('anna')
        response = self.client.post(reverse('register'), {
            'username': 'Anna',
            'email': 'bad-email',
            'password1': 'VeryStrongPass9',
            'password2': 'DifferentPass9',
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(User.objects.filter(username='anna').count(), 1)
        self.assertEqual(User.objects.count(), 1)
        self.assertTrue(response.context['form'].errors)

    def test_register_weak_password_and_duplicate_email(self):
        make_user('anna', 'StrongPass123', email='anna@example.com')
        response = self.client.post(reverse('register'), {
            'username': 'maria',
            'email': 'anna@example.com',
            'password1': '123',
            'password2': '123',
        })
        self.assertEqual(response.status_code, 200)
        self.assertFalse(User.objects.filter(username='maria').exists())

    def test_authenticated_register_redirects(self):
        self.client.force_login(make_user())
        response = self.client.get(reverse('register'))
        self.assertRedirects(response, reverse('today'))

    def test_logout_is_post_only(self):
        self.client.force_login(make_user())
        self.assertEqual(self.client.get(reverse('logout')).status_code, 405)
        response = self.client.post(reverse('logout'))
        self.assertRedirects(response, reverse('landing'))


class AppPageTests(ApiTestCase):
    def test_pages_require_login(self):
        anon = Client()
        for url in [
            reverse('today'),
            reverse('calendar'),
            reverse('all_tasks'),
            reverse('packs'),
            reverse('pack_detail', args=[1]),
            reverse('settings'),
            reverse('day', args=['2026-12-27']),
        ]:
            response = anon.get(url)
            self.assertEqual(response.status_code, 302, url)
            self.assertTrue(response['Location'].startswith(reverse('login')), url)

    def test_today_page_renders_config(self):
        response = self.client.get(reverse('today'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'id="page-config"')
        self.assertContains(response, 'id="day-page"')
        self.assertContains(response, 'id="task-modal"')
        self.assertContains(response, 'id="task-recurrence"')
        self.assertContains(response, 'name="csrf-token"')
        config = response.context['app_config']
        self.assertEqual(config['page'], 'day')
        self.assertEqual(config['today'], timezone.localdate().isoformat())
        self.assertEqual(config['day']['date'], timezone.localdate().isoformat())
        self.assertEqual(config['user']['username'], self.user.username)
        self.assertEqual(config['user']['actionToken'], str(self.profile.action_token))
        self.assertEqual(config['defaults']['remindBefore'], 15)
        self.assertEqual(config['defaults']['repeatInterval'], 10)
        self.assertEqual(config['defaults']['allDayTime'], '09:00')
        self.assertEqual(len(config['defaults']['remindPresets']), len(services.REMIND_PRESETS))
        self.assertEqual(len(config['defaults']['repeatPresets']), len(services.REPEAT_PRESETS))
        self.assertEqual(len(config['defaults']['recurrencePresets']), len(services.RECURRENCE_PRESETS))
        # monthsGenitive — обычный JS-массив с января по декабрь (0-based)
        self.assertEqual(config['locale']['monthsGenitive'][0], 'января')
        self.assertEqual(config['locale']['monthsGenitive'][11], 'декабря')
        self.assertEqual(len(config['locale']['monthsGenitive']), 12)
        self.assertEqual(config['locale']['months'][12], 'Декабрь')
        self.assertEqual(config['locale']['weekdaysShort'][0], 'Пн')
        self.assertEqual(config['locale']['weekdaysDative'][0], 'понедельникам')
        if push.PUSH_AVAILABLE:
            self.assertTrue(config['push']['supported'])
            self.assertEqual(len(config['push']['publicKey']), 87)
        self.assertEqual(config['urls']['tasks'], reverse('api_tasks'))

    def test_day_page_specific_date(self):
        target = timezone.localdate() + timedelta(days=19)
        response = self.client.get(reverse('day', args=[target.isoformat()]))
        self.assertEqual(response.status_code, 200)
        config = response.context['app_config']
        self.assertEqual(config['day']['date'], target.isoformat())
        self.assertFalse(config['day']['isToday'])
        self.assertFalse(response.context['is_past'])
        self.assertEqual(response.context['date_number'], target.day)
        self.assertEqual(response.context['date_month'], services.MONTHS_GENITIVE[target.month])
        self.assertEqual(response.context['date_year'], target.year)
        self.assertEqual(response.context['weekday_name'], services.WEEKDAYS_FULL[target.weekday()])
        self.assertContains(response, str(target.day))
        self.assertContains(response, services.MONTHS_GENITIVE[target.month])

    def test_day_page_past_date(self):
        target = timezone.localdate() - timedelta(days=3)
        response = self.client.get(reverse('day', args=[target.isoformat()]))
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context['is_past'])
        self.assertFalse(response.context['is_today'])

    def test_today_page_redirects_via_day_alias(self):
        today = timezone.localdate()
        response = self.client.get(reverse('day', args=[today.isoformat()]))
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context['app_config']['day']['isToday'])

    def test_day_page_invalid_date_returns_404(self):
        response = self.client.get('/day/not-a-date/')
        self.assertEqual(response.status_code, 404)
        self.assertContains(response, '404', status_code=404)

    def test_calendar_page(self):
        response = self.client.get(reverse('calendar'))
        self.assertEqual(response.status_code, 200)
        config = response.context['app_config']
        today = timezone.localdate()
        self.assertEqual(config['calendar'], {'year': today.year, 'month': today.month})
        self.assertEqual(config['page'], 'calendar')
        self.assertContains(response, 'id="cal-grid"')

    def test_plans_page_scopes(self):
        for scope in ('upcoming', 'overdue', 'done', 'all'):
            response = self.client.get(reverse('all_tasks'), {'scope': scope})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.context['app_config']['scope'], scope)
        response = self.client.get(reverse('all_tasks'), {'scope': 'bogus'})
        self.assertEqual(response.context['app_config']['scope'], 'upcoming')

    def test_settings_page_and_post(self):
        response = self.client.get(reverse('settings'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'id="settings-form"')
        self.assertEqual(response.context['app_config']['page'], 'settings')

        response = self.client.post(reverse('settings'), {
            'default_remind_before': '30',
            'default_repeat_interval': '15',
            'all_day_time': '08:30',
            'quiet_hours_enabled': 'on',
            'quiet_start': '22:00',
            'quiet_end': '07:00',
        })
        self.assertRedirects(response, reverse('settings'))
        self.profile.refresh_from_db()
        self.assertEqual(self.profile.default_remind_before, 30)
        self.assertEqual(self.profile.default_repeat_interval, 15)
        self.assertEqual(self.profile.all_day_time, time(8, 30))
        self.assertTrue(self.profile.quiet_hours_enabled)
        self.assertEqual(self.profile.quiet_start, time(22, 0))
        self.assertEqual(self.profile.quiet_end, time(7, 0))

    def test_settings_quiet_hours_can_be_disabled(self):
        response = self.client.post(reverse('settings'), {
            'default_remind_before': '15',
            'default_repeat_interval': '10',
            'all_day_time': '09:00',
            'quiet_start': '23:00',
            'quiet_end': '08:00',
        })
        self.assertRedirects(response, reverse('settings'))
        self.profile.refresh_from_db()
        self.assertFalse(self.profile.quiet_hours_enabled)

    def test_settings_same_quiet_bounds_rejected(self):
        response = self.client.post(reverse('settings'), {
            'default_remind_before': '15',
            'default_repeat_interval': '10',
            'all_day_time': '09:00',
            'quiet_hours_enabled': 'on',
            'quiet_start': '23:00',
            'quiet_end': '23:00',
        })
        self.assertEqual(response.status_code, 200)
        self.profile.refresh_from_db()
        self.assertEqual(self.profile.quiet_start, time(23, 0))
        self.assertEqual(self.profile.quiet_end, time(8, 0))

    def test_settings_invalid_values(self):
        response = self.client.post(reverse('settings'), {
            'default_remind_before': '17',
            'default_repeat_interval': '10',
            'all_day_time': '99:99',
            'quiet_start': '23:00',
            'quiet_end': '08:00',
        })
        self.assertEqual(response.status_code, 200)
        self.profile.refresh_from_db()
        self.assertEqual(self.profile.default_remind_before, 15)

    def test_packs_page_renders_config(self):
        response = self.client.get(reverse('packs'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'id="packs-page"')
        self.assertContains(response, 'id="pack-modal"')
        self.assertContains(response, 'id="packs-area"')
        self.assertContains(response, 'data-new-pack')
        self.assertContains(response, 'daybook/js/packs.js')
        self.assertNotContains(response, 'daybook/js/pack.js')
        config = response.context['app_config']
        self.assertEqual(config['page'], 'packs')
        self.assertEqual(config['urls']['packs'], reverse('api_packs'))
        self.assertEqual(config['urls']['packsPage'], reverse('packs'))
        self.assertEqual(config['urls']['packItems'], '/api/pack-items/')
        self.assertEqual(response.context['active_nav'], 'packs')

    def test_pack_detail_page_renders_config(self):
        today = timezone.localdate()
        pack = TaskPack.objects.create(
            user=self.user, name='Утренняя рутина', recurrence='daily', start_date=today,
        )
        response = self.client.get(reverse('pack_detail', args=[pack.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'id="pack-page"')
        self.assertContains(response, 'Утренняя рутина')
        self.assertContains(response, 'id="pack-quick-add"')
        self.assertContains(response, 'id="pack-modal"')
        self.assertContains(response, 'daybook/js/packs.js')
        self.assertContains(response, 'daybook/js/pack.js')
        config = response.context['app_config']
        self.assertEqual(config['page'], 'pack')
        self.assertEqual(config['pack'], {'id': pack.pk})
        self.assertEqual(response.context['page_title'], 'Утренняя рутина')
        self.assertEqual(response.context['active_nav'], 'packs')

    def test_pack_detail_page_foreign_or_missing_404(self):
        today = timezone.localdate()
        foreign = TaskPack.objects.create(
            user=self.other, name='Чужая пачка', recurrence='daily', start_date=today,
        )
        self.assertEqual(
            self.client.get(reverse('pack_detail', args=[foreign.pk])).status_code, 404
        )
        self.assertEqual(
            self.client.get(reverse('pack_detail', args=[999999])).status_code, 404
        )


class PwaTests(TestCase):
    def test_manifest(self):
        response = self.client.get(reverse('manifest'))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Type'], 'application/manifest+json')
        data = json.loads(response.content)
        self.assertEqual(data['short_name'], 'Мой день')
        self.assertIn('Мой день', data['name'])
        self.assertEqual(data['start_url'], '/today/')
        self.assertEqual(data['scope'], '/')
        self.assertEqual(data['display'], 'standalone')
        self.assertEqual(data['lang'], 'ru')
        sizes = {icon['sizes'] for icon in data['icons']}
        self.assertIn('192x192', sizes)
        self.assertIn('512x512', sizes)

    def test_service_worker(self):
        response = self.client.get(reverse('service_worker'))
        self.assertEqual(response.status_code, 200)
        self.assertIn('javascript', response['Content-Type'])
        self.assertEqual(response['Service-Worker-Allowed'], '/')
        content = response.content.decode('utf-8')
        self.assertIn('addEventListener(\'push\'', content)
        self.assertIn('addEventListener(\'notificationclick\'', content)
        self.assertIn('/api/push/action/', content)
        self.assertIn('/offline/', content)
        self.assertIn('notiific-v7', content)
        self.assertIn('/static/daybook/js/packs.js', content)
        self.assertIn('/static/daybook/js/pack.js', content)

    def test_offline_page(self):
        response = self.client.get(reverse('offline'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Мой день')

    def test_custom_404(self):
        response = self.client.get('/this-page-does-not-exist/')
        self.assertEqual(response.status_code, 404)
        self.assertContains(response, '404', status_code=404)
        self.assertContains(response, '/today/', status_code=404)

    def test_static_assets_exist(self):
        from django.contrib.staticfiles import finders

        for asset in [
            'daybook/css/tokens.css', 'daybook/css/app.css', 'daybook/css/site.css',
            'daybook/js/core.js', 'daybook/js/day.js', 'daybook/js/calendar.js',
            'daybook/js/plans.js', 'daybook/js/packs.js', 'daybook/js/pack.js',
            'daybook/js/settings.js', 'daybook/js/site.js', 'daybook/js/sw.js',
            'daybook/icons/icon-192.png', 'daybook/icons/icon-512.png', 'daybook/icons/favicon.svg',
        ]:
            self.assertIsNotNone(finders.find(asset), asset)
