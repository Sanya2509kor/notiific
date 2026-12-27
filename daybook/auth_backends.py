from django.contrib.auth import get_user_model
from django.contrib.auth.backends import ModelBackend


class EmailOrUsernameBackend(ModelBackend):
    """Позволяет входить как по логину, так и по email."""

    def authenticate(self, request, username=None, password=None, **kwargs):
        UserModel = get_user_model()
        if username is None:
            username = kwargs.get(UserModel.USERNAME_FIELD)
        if username is None or password is None:
            return None

        login = username.strip()
        user = UserModel._default_manager.filter(username__iexact=login).first()
        if user is None:
            user = UserModel._default_manager.filter(email__iexact=login).first()
        if user is None:
            # Запускаем хэширование, чтобы время ответа не зависело от наличия логина.
            UserModel().set_password(password)
            return None
        if user.check_password(password) and self.user_can_authenticate(user):
            return user
        return None
