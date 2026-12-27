import uuid
from datetime import time

from django.conf import settings
from django.db import models
from django.db.models.signals import post_save
from django.dispatch import receiver


class Profile(models.Model):
    """Настройки пользователя: напоминания, «тихие часы» и токен для кнопок в push."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='profile'
    )
    action_token = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    default_remind_before = models.PositiveIntegerField(default=15)
    default_repeat_interval = models.PositiveIntegerField(default=10)
    all_day_time = models.TimeField(default=time(9, 0))
    quiet_hours_enabled = models.BooleanField(default=True)
    quiet_start = models.TimeField(default=time(23, 0))
    quiet_end = models.TimeField(default=time(8, 0))
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f'Профиль {self.user}'


class Task(models.Model):
    class Status(models.TextChoices):
        PLANNED = 'planned', 'Запланировано'
        IN_PROGRESS = 'in_progress', 'В работе'
        DONE = 'done', 'Выполнено'

    class Priority(models.TextChoices):
        LOW = 'low', 'Низкий'
        NORMAL = 'normal', 'Обычный'
        HIGH = 'high', 'Высокий'

    class Stage(models.TextChoices):
        ADVANCE = 'advance', 'Напоминание заранее'
        DUE = 'due', 'Пора выполнять'
        REPEAT = 'repeat', 'Повтор после срока'
        SNOOZED = 'snoozed', 'Отложено'

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='tasks'
    )
    title = models.CharField('Название', max_length=200)
    notes = models.TextField('Заметка', blank=True)
    date = models.DateField('Дата')
    due_time = models.TimeField('Время', null=True, blank=True)
    priority = models.CharField(
        'Приоритет', max_length=10, choices=Priority.choices, default=Priority.NORMAL
    )
    status = models.CharField(
        'Статус', max_length=12, choices=Status.choices, default=Status.PLANNED
    )
    remind_before = models.PositiveIntegerField('Напомнить заранее, мин', default=15)
    repeat_interval = models.PositiveIntegerField('Повторять каждые, мин', default=10)

    # Состояние планировщика напоминаний
    next_notify_at = models.DateTimeField('Следующее уведомление', null=True, blank=True)
    notify_stage = models.CharField(
        'Этап уведомления', max_length=10, choices=Stage.choices, default=Stage.ADVANCE
    )
    notify_count = models.PositiveIntegerField('Отправлено уведомлений', default=0)
    last_notified_at = models.DateTimeField('Последнее уведомление', null=True, blank=True)

    started_at = models.DateTimeField('Начато', null=True, blank=True)
    completed_at = models.DateTimeField('Выполнено', null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['date', 'due_time', 'created_at']
        indexes = [
            models.Index(fields=['user', 'date'], name='task_user_date_idx'),
            models.Index(fields=['status', 'next_notify_at'], name='task_due_notify_idx'),
        ]

    def __str__(self):
        return f'{self.date} {self.title}'


class PushSubscription(models.Model):
    """Подписка браузера/устройства на Web Push."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='push_subscriptions'
    )
    endpoint = models.TextField('Endpoint', unique=True)
    p256dh = models.CharField('Ключ p256dh', max_length=255)
    auth = models.CharField('Ключ auth', max_length=255)
    user_agent = models.CharField('Устройство', max_length=300, blank=True)
    active = models.BooleanField('Активна', default=True)
    failure_count = models.PositiveIntegerField('Ошибок подряд', default=0)
    last_success_at = models.DateTimeField('Последняя доставка', null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f'{self.user} · {self.endpoint[:48]}…'


class NotificationLog(models.Model):
    """Каждое отправленное напоминание — для push, резервных уведомлений и ленты событий."""

    class Kind(models.TextChoices):
        ADVANCE = 'advance', 'Заранее'
        DUE = 'due', 'Пора'
        REPEAT = 'repeat', 'Повтор'
        SNOOZED = 'snoozed', 'Отложено'
        TEST = 'test', 'Проверка'

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='notification_logs'
    )
    task = models.ForeignKey(
        Task, on_delete=models.CASCADE, related_name='notifications', null=True, blank=True
    )
    kind = models.CharField('Тип', max_length=10, choices=Kind.choices)
    title = models.CharField('Заголовок', max_length=255)
    body = models.TextField('Текст', blank=True)
    push_sent = models.BooleanField('Доставлено push-ом', default=False)
    push_total = models.PositiveIntegerField('Подписок', default=0)
    push_ok = models.PositiveIntegerField('Доставлено', default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['id']
        indexes = [models.Index(fields=['user', 'id'], name='log_user_id_idx')]

    def __str__(self):
        return f'#{self.pk} {self.kind}: {self.title}'


@receiver(post_save, sender=settings.AUTH_USER_MODEL)
def create_profile_for_new_user(sender, instance, created, **kwargs):
    if created:
        Profile.objects.get_or_create(user=instance)
