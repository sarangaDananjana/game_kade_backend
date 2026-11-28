from django.db import models
from django.contrib.auth.models import AbstractBaseUser, PermissionsMixin, BaseUserManager
from django.utils import timezone
from django.conf import settings
from django.core.validators import URLValidator


class CustomUserManager(BaseUserManager):
    def create_user(self, phone_number, password=None, **extra_fields):
        if not phone_number:
            raise ValueError('The Phone Number must be set')
        user = self.model(phone_number=phone_number, **extra_fields)
        # We might not need a password for OTP login, but Django expects the field
        if password:
            user.set_password(password)
        else:
            user.set_unusable_password()
        user.save(using=self._db)
        return user

    def create_superuser(self, phone_number, password=None, **extra_fields):
        extra_fields.setdefault('is_staff', True)
        extra_fields.setdefault('is_superuser', True)
        extra_fields.setdefault('is_active', True)
        return self.create_user(phone_number, password, **extra_fields)


class CustomUser(AbstractBaseUser, PermissionsMixin):

    ROLE_CHOICES = (
        ('customer', 'Customer'),
        ('owner', 'Owner'),
        ('rider', 'Rider'),
        ('admin', 'Admin'),  # Optional, for your backend managers
    )

    phone_number = models.CharField(max_length=15, unique=True)
    name = models.CharField(max_length=255, blank=True, null=True)
    # Set true by default, or false if you want strict verification first
    is_active = models.BooleanField(default=True)
    is_staff = models.BooleanField(default=False)
    date_joined = models.DateTimeField(default=timezone.now)
    first_otp_login_at = models.DateTimeField(null=True, blank=True, editable=False)
    role = models.CharField(
        max_length=20, choices=ROLE_CHOICES, default='customer')  # <-- NEW FIELD

    objects = CustomUserManager()

    USERNAME_FIELD = 'phone_number'
    REQUIRED_FIELDS = []

    def __str__(self):
        return f"{self.phone_number}"

    @property
    def multivendor_locations(self):
        return self.locations

    @property
    def multivendor_orders(self):
        return self.orders

    @property
    def multivendor_assigned_deliveries(self):
        return self.assigned_deliveries


class OTP(models.Model):
    user = models.ForeignKey(
        CustomUser, on_delete=models.CASCADE, related_name='otps')
    otp_code = models.CharField(max_length=6)
    created_at = models.DateTimeField(auto_now_add=True)
    is_used = models.BooleanField(default=False)
    failed_attempts = models.PositiveSmallIntegerField(default=0)

    @property
    def expires_at(self):
        return self.created_at + timezone.timedelta(minutes=5)

    def is_valid(self):
        return (timezone.now() <= self.expires_at and not self.is_used and
                self.failed_attempts < getattr(settings, 'OTP_MAX_FAILED_ATTEMPTS', 5))


class SMSBroadcast(models.Model):
    class Audience(models.TextChoices):
        ALL = 'all', 'All registered users'
        VERIFIED = 'verified', 'Users with a recorded OTP login'

    message = models.TextField()
    audience = models.CharField(max_length=12, choices=Audience, default=Audience.ALL)
    created_by = models.ForeignKey(CustomUser, null=True, on_delete=models.SET_NULL, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    queued_at = models.DateTimeField(null=True)

    class Meta:
        verbose_name = 'SMS broadcast'


class SMSRecipient(models.Model):
    class Status(models.TextChoices):
        PENDING = 'pending', 'Pending'
        SENDING = 'sending', 'Submitting'
        SENT = 'sent', 'Sent'
        BLOCKED = 'blocked', 'Blocked'
        FAILED = 'failed', 'Failed'
        UNKNOWN = 'unknown', 'Unconfirmed'

    broadcast = models.ForeignKey(SMSBroadcast, on_delete=models.CASCADE, related_name='recipients')
    user = models.ForeignKey(CustomUser, null=True, on_delete=models.SET_NULL, related_name='+')
    phone_ending = models.CharField(max_length=4)
    phone_digest = models.CharField(max_length=64, blank=True)
    status = models.CharField(max_length=12, choices=Status, default=Status.PENDING)
    reason = models.CharField(max_length=160, blank=True)
    provider_reference = models.CharField(max_length=100, blank=True)
    attempted_at = models.DateTimeField(null=True)

    class Meta:
        indexes = [models.Index(fields=['status', 'broadcast'])]

    @property
    def masked_phone(self):
        return '•••• ' + self.phone_ending


class AppVersion(models.Model):
    version_code = models.IntegerField(
        help_text="The internal version code (e.g., 10, 11)")
    link = models.URLField(help_text="Link to download or view the app update")
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"Version: {self.version_code}"


class LegacyAppVersion(models.Model):
    VERSION_CHOICES = (
        (0, '0 — Decommissioned: block access'),
        (1, '1 — Retiring soon: allow users to continue'),
    )

    version_code = models.PositiveSmallIntegerField(
        choices=VERSION_CHOICES,
        unique=True,
        help_text='0 takes precedence over 1 when both records exist.',
    )
    link = models.URLField(
        validators=[URLValidator(schemes=('http', 'https'))],
        help_text='Download link for the new MealDrop app, not the legacy app.',
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ('version_code',)
        constraints = [
            models.CheckConstraint(
                condition=models.Q(version_code__in=(0, 1)),
                name='legacy_app_version_code_0_or_1',
            ),
        ]

    def __str__(self):
        return self.get_version_code_display()
