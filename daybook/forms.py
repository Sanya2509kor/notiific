from django import forms
from django.contrib.auth import get_user_model, password_validation
from django.contrib.auth.forms import AuthenticationForm
from django.contrib.auth.validators import UnicodeUsernameValidator
from django.core.exceptions import ValidationError

from .services import REMIND_PRESETS, REPEAT_PRESETS

User = get_user_model()


class LoginForm(AuthenticationForm):
    username = forms.CharField(
        label='Логин или email',
        widget=forms.TextInput(
            attrs={
                'autocomplete': 'username',
                'autofocus': True,
                'placeholder': 'Логин или email',
                'class': 'field-input',
            }
        ),
    )
    password = forms.CharField(
        label='Пароль',
        strip=False,
        widget=forms.PasswordInput(
            attrs={
                'autocomplete': 'current-password',
                'placeholder': 'Ваш пароль',
                'class': 'field-input',
            }
        ),
    )
    error_messages = {
        'invalid_login': 'Неверный логин или пароль. Проверьте раскладку клавиатуры и попробуйте снова.',
        'inactive': 'Этот аккаунт отключён.',
    }


class RegisterForm(forms.Form):
    username = forms.CharField(
        label='Логин',
        max_length=150,
        widget=forms.TextInput(
            attrs={
                'autocomplete': 'username',
                'autofocus': True,
                'placeholder': 'Например, anna',
                'class': 'field-input',
            }
        ),
        help_text='Латинские или русские буквы, цифры и символы @ . + - _',
    )
    email = forms.EmailField(
        label='Email',
        required=False,
        widget=forms.EmailInput(
            attrs={
                'autocomplete': 'email',
                'placeholder': 'anna@example.com',
                'class': 'field-input',
            }
        ),
        help_text='Необязательно. Пригодится, чтобы входить по email.',
    )
    password1 = forms.CharField(
        label='Пароль',
        strip=False,
        widget=forms.PasswordInput(
            attrs={
                'autocomplete': 'new-password',
                'placeholder': 'Минимум 8 символов',
                'class': 'field-input',
            }
        ),
    )
    password2 = forms.CharField(
        label='Повторите пароль',
        strip=False,
        widget=forms.PasswordInput(
            attrs={
                'autocomplete': 'new-password',
                'placeholder': 'Ещё раз',
                'class': 'field-input',
            }
        ),
    )

    def clean_username(self):
        username = self.cleaned_data['username'].strip()
        UnicodeUsernameValidator(message='Логин может содержать только буквы, цифры и символы @ . + - _')(
            username
        )
        if User.objects.filter(username__iexact=username).exists():
            raise ValidationError('Этот логин уже занят. Придумайте другой.')
        return username

    def clean_email(self):
        email = (self.cleaned_data.get('email') or '').strip().lower()
        if email and User.objects.filter(email__iexact=email).exists():
            raise ValidationError('Этот email уже используется другим аккаунтом.')
        return email

    def clean(self):
        cleaned = super().clean()
        password1 = cleaned.get('password1')
        password2 = cleaned.get('password2')
        if password1 and password2 and password1 != password2:
            self.add_error('password2', 'Пароли не совпадают.')
        elif password1:
            temp_user = User(
                username=cleaned.get('username') or '',
                email=cleaned.get('email') or '',
            )
            try:
                password_validation.validate_password(password1, temp_user)
            except ValidationError as exc:
                self.add_error('password1', exc)
        return cleaned

    def save(self):
        return User.objects.create_user(
            username=self.cleaned_data['username'],
            email=self.cleaned_data.get('email', ''),
            password=self.cleaned_data['password1'],
        )


class SettingsForm(forms.Form):
    default_remind_before = forms.TypedChoiceField(
        label='Напоминать заранее по умолчанию',
        choices=REMIND_PRESETS,
        coerce=int,
        widget=forms.Select(attrs={'class': 'field-input'}),
    )
    default_repeat_interval = forms.TypedChoiceField(
        label='Повторять, если задача не начата',
        choices=REPEAT_PRESETS,
        coerce=int,
        widget=forms.Select(attrs={'class': 'field-input'}),
    )
    all_day_time = forms.TimeField(
        label='Время для задач без указанного часа',
        widget=forms.TimeInput(attrs={'type': 'time', 'class': 'field-input'}, format='%H:%M'),
        input_formats=['%H:%M', '%H:%M:%S'],
        help_text='В это время напомним о задаче «на весь день».',
    )
    quiet_hours_enabled = forms.BooleanField(
        label='Не повторять напоминания ночью',
        required=False,
        help_text='Уведомления «пора» и «заранее» придут как обычно, а повторы после срока ночью ждут до утра.',
        widget=forms.CheckboxInput(attrs={'class': 'switch-input'}),
    )
    quiet_start = forms.TimeField(
        label='Начало',
        widget=forms.TimeInput(attrs={'type': 'time', 'class': 'field-input'}, format='%H:%M'),
        input_formats=['%H:%M', '%H:%M:%S'],
    )
    quiet_end = forms.TimeField(
        label='Конец',
        widget=forms.TimeInput(attrs={'type': 'time', 'class': 'field-input'}, format='%H:%M'),
        input_formats=['%H:%M', '%H:%M:%S'],
    )

    def __init__(self, *args, profile=None, **kwargs):
        self.profile = profile
        initial = kwargs.pop('initial', {}) or {}
        if profile is not None:
            initial = {
                'default_remind_before': profile.default_remind_before,
                'default_repeat_interval': profile.default_repeat_interval,
                'all_day_time': profile.all_day_time,
                'quiet_hours_enabled': profile.quiet_hours_enabled,
                'quiet_start': profile.quiet_start,
                'quiet_end': profile.quiet_end,
                **initial,
            }
        super().__init__(*args, initial=initial, **kwargs)

    def clean(self):
        cleaned = super().clean()
        if cleaned.get('quiet_hours_enabled'):
            start, end = cleaned.get('quiet_start'), cleaned.get('quiet_end')
            if start and end and start == end:
                raise ValidationError('Начало и конец «тихих часов» не должны совпадать.')
        return cleaned

    def save(self, profile):
        profile.default_remind_before = self.cleaned_data['default_remind_before']
        profile.default_repeat_interval = self.cleaned_data['default_repeat_interval']
        profile.all_day_time = self.cleaned_data['all_day_time']
        profile.quiet_hours_enabled = self.cleaned_data['quiet_hours_enabled']
        profile.quiet_start = self.cleaned_data['quiet_start']
        profile.quiet_end = self.cleaned_data['quiet_end']
        profile.save()
        return profile
