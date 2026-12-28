from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path

from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import LoginView
from django.db.models import Max
from django.http import Http404, HttpResponse
from django.shortcuts import redirect, render
from django.templatetags.static import static
from django.urls import reverse, reverse_lazy
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_GET

from . import push
from .forms import LoginForm, RegisterForm, SettingsForm
from .models import NotificationLog, PushSubscription, TaskPack
from .services import (
    MONTHS_GENITIVE,
    RECURRENCE_PRESETS,
    REMIND_PRESETS,
    REPEAT_PRESETS,
    WEEKDAYS_DATIVE,
    WEEKDAYS_FULL,
    WEEKDAYS_SHORT,
    get_profile,
)

MONTHS_NOMINATIVE = [
    '', 'Январь', 'Февраль', 'Март', 'Апрель', 'Май', 'Июнь',
    'Июль', 'Август', 'Сентябрь', 'Октябрь', 'Ноябрь', 'Декабрь',
]
PAGE_TITLES = {
    'day': 'Сегодня',
    'calendar': 'Календарь',
    'all': 'Все планы',
    'packs': 'Пачки',
    'settings': 'Настройки',
}


def safe_next_url(request, fallback: str) -> str:
    candidate = request.POST.get('next') or request.GET.get('next') or ''
    if candidate and url_has_allowed_host_and_scheme(
        candidate, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    ):
        return candidate
    return fallback


def build_app_config(request, page: str, **extra) -> dict:
    profile = get_profile(request.user)
    latest_id = (
        NotificationLog.objects.filter(user=request.user)
        .exclude(kind=NotificationLog.Kind.TEST)
        .aggregate(m=Max('id'))['m']
        or 0
    )
    config = {
        'page': page,
        'today': timezone.localdate().isoformat(),
        'nowTs': int(timezone.now().timestamp() * 1000),
        'feedLatestId': latest_id,
        'user': {
            'username': request.user.username,
            'actionToken': str(profile.action_token),
        },
        'defaults': {
            'remindBefore': profile.default_remind_before,
            'repeatInterval': profile.default_repeat_interval,
            'allDayTime': profile.all_day_time.strftime('%H:%M'),
            'remindPresets': [{'value': v, 'label': label} for v, label in REMIND_PRESETS],
            'repeatPresets': [{'value': v, 'label': label} for v, label in REPEAT_PRESETS],
            'recurrencePresets': [{'value': v, 'label': label} for v, label in RECURRENCE_PRESETS],
        },
        'locale': {
            # months — с индексом-месяцем (1..12) для календаря,
            # monthsGenitive — обычный JS-массив с 0 (январь..декабрь)
            'months': MONTHS_NOMINATIVE,
            'monthsGenitive': MONTHS_GENITIVE[1:],
            'weekdaysShort': WEEKDAYS_SHORT,
            'weekdaysFull': WEEKDAYS_FULL,
            'weekdaysDative': WEEKDAYS_DATIVE,
        },
        'push': {
            'publicKey': push.get_public_key(),
            'supported': bool(push.PUSH_AVAILABLE),
        },
        'urls': {
            'tasks': reverse('api_tasks'),
            'packs': reverse('api_packs'),
            'packsPage': reverse('packs'),
            'packItems': '/api/pack-items/',
            'feed': reverse('api_feed'),
            'pushKey': reverse('api_push_key'),
            'pushSubscribe': reverse('api_push_subscribe'),
            'pushUnsubscribe': reverse('api_push_unsubscribe'),
            'pushTest': reverse('api_push_test'),
            'today': reverse('today'),
        },
    }
    config.update(extra)
    return config


# ---------------------------------------------------------------------------
# Публичные страницы
# ---------------------------------------------------------------------------

def landing_view(request):
    if request.user.is_authenticated:
        return redirect('today')
    return render(request, 'daybook/landing.html')


class AppLoginView(LoginView):
    template_name = 'daybook/auth/login.html'
    authentication_form = LoginForm
    redirect_authenticated_user = True

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['next'] = self.request.GET.get('next') or self.request.POST.get('next') or ''
        return context

    def get_success_url(self):
        return safe_next_url(self.request, str(reverse_lazy('today')))


def register_view(request):
    if request.user.is_authenticated:
        return redirect('today')
    next_url = request.GET.get('next') or request.POST.get('next') or ''
    if request.method == 'POST':
        form = RegisterForm(request.POST)
        if form.is_valid():
            user = form.save()
            login(request, user, backend='daybook.auth_backends.EmailOrUsernameBackend')
            messages.success(request, f'Добро пожаловать, {user.username}! Давайте спланируем ваш день.')
            fallback = str(reverse_lazy('today'))
            target = safe_next_url(request, fallback)
            return redirect(target)
    else:
        form = RegisterForm()
    return render(request, 'daybook/auth/register.html', {'form': form, 'next': next_url})


@require_GET
def offline_view(request):
    return render(request, 'daybook/offline.html')


def custom_404(request, exception=None):
    return render(request, 'daybook/404.html', status=404)


# ---------------------------------------------------------------------------
# Приложение
# ---------------------------------------------------------------------------

@login_required
def today_view(request):
    return _render_day(request, None)


@login_required
def day_view(request, date_str: str):
    try:
        selected = date.fromisoformat(date_str)
    except ValueError:
        raise Http404('Некорректная дата')
    return _render_day(request, selected)


def _render_day(request, selected: date | None):
    today = timezone.localdate()
    is_today = selected is None or selected == today
    selected = selected or today
    config = build_app_config(
        request,
        'day',
        day={
            'date': selected.isoformat(),
            'isToday': is_today,
            'prev': (selected - timedelta(days=1)).isoformat(),
            'next': (selected + timedelta(days=1)).isoformat(),
        },
    )
    context = {
        'app_config': config,
        'page_title': PAGE_TITLES['day'],
        'selected_date': selected.isoformat(),
        'prev_iso': (selected - timedelta(days=1)).isoformat(),
        'next_iso': (selected + timedelta(days=1)).isoformat(),
        'is_today': is_today,
        'is_past': selected < today,
        'date_number': selected.day,
        'date_month': MONTHS_GENITIVE[selected.month],
        'date_month_nom': MONTHS_NOMINATIVE[selected.month],
        'date_year': selected.year,
        'weekday_name': WEEKDAYS_FULL[selected.weekday()],
        'active_nav': 'today',
    }
    return render(request, 'daybook/app/day.html', context)


@login_required
def calendar_view(request):
    today = timezone.localdate()
    config = build_app_config(
        request,
        'calendar',
        calendar={'year': today.year, 'month': today.month},
    )
    return render(
        request,
        'daybook/app/calendar.html',
        {'app_config': config, 'page_title': PAGE_TITLES['calendar'], 'active_nav': 'calendar'},
    )


@login_required
def all_tasks_view(request):
    scope = request.GET.get('scope', 'upcoming')
    if scope not in {'upcoming', 'overdue', 'done', 'all'}:
        scope = 'upcoming'
    config = build_app_config(request, 'all', scope=scope)
    return render(
        request,
        'daybook/app/all_tasks.html',
        {'app_config': config, 'page_title': PAGE_TITLES['all'], 'active_nav': 'all'},
    )


@login_required
def packs_view(request):
    config = build_app_config(request, 'packs')
    return render(
        request,
        'daybook/app/packs.html',
        {'app_config': config, 'page_title': PAGE_TITLES['packs'], 'active_nav': 'packs'},
    )


@login_required
def pack_detail_view(request, pk: int):
    pack = TaskPack.objects.filter(pk=pk, user=request.user).first()
    if pack is None:
        raise Http404('Пачка не найдена')
    config = build_app_config(request, 'pack', pack={'id': pack.pk})
    return render(
        request,
        'daybook/app/pack.html',
        {
            'app_config': config,
            'page_title': pack.name,
            'active_nav': 'packs',
            'pack': pack,
        },
    )


@login_required
def settings_view(request):
    profile = get_profile(request.user)
    if request.method == 'POST':
        form = SettingsForm(request.POST, profile=profile)
        if form.is_valid():
            form.save(profile)
            messages.success(request, 'Настройки сохранены.')
            return redirect('settings')
    else:
        form = SettingsForm(profile=profile)

    config = build_app_config(request, 'settings')
    subscription_count = PushSubscription.objects.filter(user=request.user, active=True).count()
    return render(
        request,
        'daybook/app/settings.html',
        {
            'app_config': config,
            'page_title': PAGE_TITLES['settings'],
            'active_nav': 'settings',
            'form': form,
            'profile': profile,
            'push_supported': bool(push.PUSH_AVAILABLE),
            'subscription_count': subscription_count,
        },
    )


# ---------------------------------------------------------------------------
# PWA: manifest, service worker
# ---------------------------------------------------------------------------

@require_GET
def manifest_view(request):
    manifest = {
        'name': 'Мой день — ежедневник с напоминаниями',
        'short_name': 'Мой день',
        'description': 'Планируйте день и получайте push-уведомления заранее и вовремя. Повторим, если задача ещё не начата.',
        'lang': 'ru',
        'dir': 'ltr',
        'id': '/today/',
        'start_url': '/today/',
        'scope': '/',
        'display': 'standalone',
        'display_override': ['standalone', 'minimal-ui'],
        'orientation': 'any',
        'background_color': '#F5F1E8',
        'theme_color': '#F5F1E8',
        'categories': ['productivity', 'lifestyle'],
        'icons': [
            {'src': static('daybook/icons/icon-192.png'), 'sizes': '192x192', 'type': 'image/png', 'purpose': 'any'},
            {'src': static('daybook/icons/icon-512.png'), 'sizes': '512x512', 'type': 'image/png', 'purpose': 'any'},
            {'src': static('daybook/icons/icon-maskable-512.png'), 'sizes': '512x512', 'type': 'image/png', 'purpose': 'maskable'},
        ],
        'shortcuts': [
            {
                'name': 'Сегодня',
                'short_name': 'Сегодня',
                'url': '/today/',
                'icons': [{'src': static('daybook/icons/icon-192.png'), 'sizes': '192x192', 'type': 'image/png'}],
            },
            {
                'name': 'Календарь',
                'short_name': 'Календарь',
                'url': '/calendar/',
                'icons': [{'src': static('daybook/icons/icon-192.png'), 'sizes': '192x192', 'type': 'image/png'}],
            },
        ],
    }
    response = HttpResponse(json.dumps(manifest, ensure_ascii=False, indent=2), content_type='application/manifest+json')
    # Небольшой срок кэша: браузер быстрее подхватывает изменения названия и иконок.
    response['Cache-Control'] = 'public, max-age=300'
    return response


@require_GET
def service_worker_view(request):
    sw_path = Path(__file__).resolve().parent / 'static' / 'daybook' / 'js' / 'sw.js'
    try:
        content = sw_path.read_text(encoding='utf-8')
    except OSError:
        raise Http404('Service worker не найден')
    response = HttpResponse(content, content_type='application/javascript; charset=utf-8')
    response['Service-Worker-Allowed'] = '/'
    response['Cache-Control'] = 'no-cache, no-store, must-revalidate'
    return response
