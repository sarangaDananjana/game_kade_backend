from datetime import timedelta

import requests
from django.db import transaction
from django.db.models import Count
from django.utils import timezone
from django.utils.crypto import salted_hmac

from .models import CustomUser, SMSBroadcast, SMSRecipient
from .phone_numbers import is_placeholder_mobile_number, normalize_mobile_number
from .utils import post_textlk_sms

Status = SMSRecipient.Status


def phone_digest(phone):
    # Keep a check against number changes without retaining a second copy of the mobile number.
    return salted_hmac('users.sms-broadcast.phone', phone, algorithm='sha256').hexdigest()


def recipient_destination(raw_phone, active):
    if not active:
        return raw_phone, 'Inactive account'
    try:
        phone = normalize_mobile_number(raw_phone)
    except ValueError:
        return raw_phone, 'Invalid mobile number'
    if is_placeholder_mobile_number(phone):
        return phone, 'Placeholder number'
    return phone, ''


@transaction.atomic
def preview_broadcast(message, audience, author):
    broadcast = SMSBroadcast.objects.create(message=message, audience=audience, created_by=author)
    users = CustomUser.objects.order_by('pk')
    if audience == SMSBroadcast.Audience.VERIFIED:
        users = users.filter(first_otp_login_at__isnull=False)
    seen = set()
    rows = []
    for user_id, raw_phone, active in users.values_list('pk', 'phone_number', 'is_active').iterator():
        phone, reason = recipient_destination(raw_phone, active)
        if not reason:
            if phone in seen:
                reason = 'Duplicate mobile number'
            seen.add(phone)
        rows.append(SMSRecipient(broadcast=broadcast, user_id=user_id, phone_ending=phone[-4:],
                                 phone_digest='' if reason else phone_digest(phone), reason=reason,
                                 status=Status.BLOCKED if reason else Status.PENDING))
        if len(rows) == 500:
            SMSRecipient.objects.bulk_create(rows)
            rows.clear()
    SMSRecipient.objects.bulk_create(rows)
    return broadcast


def broadcast_counts(broadcast):
    counts = dict.fromkeys(Status.values, 0)
    counts.update(dict(broadcast.recipients.values_list('status').annotate(n=Count('pk'))))
    counts['total'] = sum(counts.values())
    counts['remaining'] = counts['pending'] + counts['sending']
    return counts


def submit_announcement(phone, message, api_key):
    try:
        response = post_textlk_sms(phone, message, api_key)
    except requests.exceptions.ConnectTimeout:
        return Status.FAILED, 'Connection timed out before submission', ''
    except requests.RequestException:
        return Status.UNKNOWN, 'Text.lk response was lost', ''

    if response.status_code >= 500 or response.status_code == 408:
        return Status.UNKNOWN, f'Text.lk returned HTTP {response.status_code}', ''
    try:
        payload = response.json()
    except ValueError:
        payload = {}
    if not isinstance(payload, dict):
        payload = {}
    data = payload.get('data')
    data = data if isinstance(data, dict) else {}
    reference = str(data.get('uid') or data.get('message_id') or '')[:100]
    status = str(payload.get('status', '')).lower()
    delivery = str(data.get('status', '')).lower()
    description = ' '.join((status, delivery))
    if status != 'success':
        description += ' ' + str(payload.get('message', '')).lower()
    if any(word in description for word in ('blacklist', 'blocked', 'opted out', 'unsubscribed', 'do not disturb', 'dnd')):
        return Status.BLOCKED, 'Blocked by Text.lk', reference
    if not 200 <= response.status_code < 300:
        return Status.FAILED, f'Text.lk returned HTTP {response.status_code}', reference
    if status in ('error', 'failed', 'fail') or delivery in ('failed', 'rejected', 'undelivered'):
        return Status.FAILED, 'Rejected by Text.lk', reference
    if status == 'success':
        return Status.SENT, 'Accepted by Text.lk', reference
    return Status.UNKNOWN, 'Unrecognized Text.lk response', reference


def process_next_recipient(api_key):
    # A worker that disappeared mid-request might already have spent the credit.
    # Expose that uncertainty in the report and never submit that row twice.
    stale_before = timezone.now() - timedelta(minutes=10)
    SMSRecipient.objects.filter(status=Status.SENDING, attempted_at__lt=stale_before).update(
        status=Status.UNKNOWN, reason='Worker stopped during submission')
    with transaction.atomic():
        queued = SMSBroadcast.objects.filter(queued_at__isnull=False).values('pk')
        row = (SMSRecipient.objects.select_for_update(skip_locked=True)
               .filter(broadcast_id__in=queued, status=Status.PENDING).order_by('pk').first())
        if row is None:
            return False
        row.status = Status.SENDING
        row.attempted_at = timezone.now()
        row.save(update_fields=('status', 'attempted_at'))

    user = CustomUser.objects.filter(pk=row.user_id).first()
    reason = 'Account deleted'
    if user:
        current_phone, reason = recipient_destination(user.phone_number, user.is_active)
        if not reason and phone_digest(current_phone) != row.phone_digest:
            reason = 'Mobile number changed after preview'
    if reason:
        status, reference = Status.BLOCKED, ''
    else:
        status, reason, reference = submit_announcement(current_phone, row.broadcast.message, api_key)
    SMSRecipient.objects.filter(pk=row.pk).update(status=status, reason=reason, provider_reference=reference)
    return True
