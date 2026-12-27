from django.contrib import admin
from django.urls import include, path

urlpatterns = [
    path('admin/', admin.site.urls),
    path('', include('daybook.urls')),
]

handler404 = 'daybook.views.custom_404'
