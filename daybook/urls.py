from django.contrib.auth.views import LogoutView
from django.templatetags.static import static
from django.urls import path
from django.views.generic import RedirectView

from . import api, views

urlpatterns = [
    # Страницы
    path('', views.landing_view, name='landing'),
    path('login/', views.AppLoginView.as_view(), name='login'),
    path('register/', views.register_view, name='register'),
    path('logout/', LogoutView.as_view(), name='logout'),
    path('today/', views.today_view, name='today'),
    path('day/<str:date_str>/', views.day_view, name='day'),
    path('calendar/', views.calendar_view, name='calendar'),
    path('plans/', views.all_tasks_view, name='all_tasks'),
    path('packs/', views.packs_view, name='packs'),
    path('packs/<int:pk>/', views.pack_detail_view, name='pack_detail'),
    path('settings/', views.settings_view, name='settings'),
    path('offline/', views.offline_view, name='offline'),

    # PWA
    path('manifest.webmanifest', views.manifest_view, name='manifest'),
    path('sw.js', views.service_worker_view, name='service_worker'),
    path('favicon.ico', RedirectView.as_view(url=static('daybook/icons/favicon.png'), permanent=True)),

    # API
    path('api/tasks/', api.tasks_view, name='api_tasks'),
    path('api/tasks/<int:pk>/', api.task_detail_view, name='api_task_detail'),
    path('api/tasks/<int:pk>/status/', api.task_status_view, name='api_task_status'),
    path('api/tasks/<int:pk>/snooze/', api.task_snooze_view, name='api_task_snooze'),
    path('api/packs/', api.packs_view, name='api_packs'),
    path('api/packs/<int:pk>/', api.pack_detail_view, name='api_pack_detail'),
    path('api/packs/<int:pk>/items/', api.pack_items_view, name='api_pack_items'),
    path('api/pack-items/<int:pk>/', api.pack_item_detail_view, name='api_pack_item_detail'),
    path('api/push/key/', api.push_key_view, name='api_push_key'),
    path('api/push/subscribe/', api.push_subscribe_view, name='api_push_subscribe'),
    path('api/push/unsubscribe/', api.push_unsubscribe_view, name='api_push_unsubscribe'),
    path('api/push/test/', api.push_test_view, name='api_push_test'),
    path('api/push/action/', api.push_action_view, name='api_push_action'),
    path('api/feed/', api.feed_view, name='api_feed'),
]

handler404 = 'daybook.views.custom_404'
