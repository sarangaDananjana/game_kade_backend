from django.db import models


class ApiRequest(models.Model):
    class Client(models.TextChoices):
        MEALDROP = 'mealdrop', 'MealDrop'
        GAMEKADE = 'gamekade', 'GameKade'
        OTHER = 'other', 'Other / untagged'

    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    request_id = models.UUIDField()
    method = models.CharField(max_length=8)
    route = models.CharField(max_length=160)
    status = models.PositiveSmallIntegerField()
    duration_ms = models.PositiveIntegerField()
    client = models.CharField(max_length=8, choices=Client)
    app_version = models.PositiveIntegerField(null=True)
    reason = models.CharField(max_length=48, blank=True)
