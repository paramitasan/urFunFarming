from accounts.permissions import IsOwnerOrReadOnly


class IsTaskOwnerOrReadOnly(IsOwnerOrReadOnly):
    # A task has its own owner field, so only the message needs saying in Plant care words
    message = 'You can only change your own tasks.'
