from django.contrib import admin

from .models import NotificationLog, Profile, PushSubscription, Task, TaskPack, TaskSeries


@admin.register(Task)
class TaskAdmin(admin.ModelAdmin):
    list_display = ('title', 'user', 'date', 'due_time', 'status', 'priority', 'series', 'next_notify_at', 'notify_stage')
    list_filter = ('status', 'priority', 'date')
    search_fields = ('title', 'notes', 'user__username')
    autocomplete_fields = ()


@admin.register(TaskSeries)
class TaskSeriesAdmin(admin.ModelAdmin):
    list_display = ('title', 'user', 'pack', 'recurrence', 'start_date', 'due_time', 'generated_until')
    list_filter = ('recurrence', 'priority')
    search_fields = ('title', 'user__username')


@admin.register(TaskPack)
class TaskPackAdmin(admin.ModelAdmin):
    list_display = ('name', 'user', 'recurrence', 'start_date', 'created_at')
    list_filter = ('recurrence',)
    search_fields = ('name', 'user__username')


@admin.register(Profile)
class ProfileAdmin(admin.ModelAdmin):
    list_display = ('user', 'default_remind_before', 'default_repeat_interval', 'quiet_hours_enabled')


@admin.register(PushSubscription)
class PushSubscriptionAdmin(admin.ModelAdmin):
    list_display = ('user', 'short_endpoint', 'active', 'failure_count', 'last_success_at', 'created_at')
    list_filter = ('active',)
    search_fields = ('user__username', 'endpoint')

    @admin.display(description='Endpoint')
    def short_endpoint(self, obj):
        return obj.endpoint[:60] + '…'


@admin.register(NotificationLog)
class NotificationLogAdmin(admin.ModelAdmin):
    list_display = ('id', 'user', 'kind', 'title', 'push_sent', 'push_ok', 'created_at')
    list_filter = ('kind', 'push_sent')
    search_fields = ('title', 'user__username')
