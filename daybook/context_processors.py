from django.utils import timezone

from .services import get_profile


def site_context(request):
    ctx = {
        'SITE_NAME': 'Мой день',
        'current_year': timezone.localdate().year,
    }
    if request.user.is_authenticated:
        ctx['profile'] = get_profile(request.user)
    return ctx
