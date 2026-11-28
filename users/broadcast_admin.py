import os

from django import forms
from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_http_methods

from .broadcasts import broadcast_counts, preview_broadcast
from .models import SMSBroadcast, SMSRecipient


class BroadcastForm(forms.Form):
    audience = forms.ChoiceField(choices=SMSBroadcast.Audience.choices, initial=SMSBroadcast.Audience.ALL)
    message = forms.CharField(widget=forms.Textarea(attrs={'rows': 4}))


def check_access(request):
    can_send = request.user.has_perm('users.add_smsbroadcast')
    if request.method == 'POST' and not can_send:
        raise PermissionDenied
    if not can_send and not request.user.has_perm('users.view_smsbroadcast'):
        raise PermissionDenied
    return can_send


@require_http_methods(['GET', 'POST'])
def broadcasts(request):
    can_send = check_access(request)
    initial = {}
    if not SMSBroadcast.objects.exists():
        initial['message'] = (
            'Meal Drop Update: The location issue from the past 2 days is now fixed. '
            'Order your favorite meals now: https://play.google.com/store/apps/details?id=com.fission.GameKade'
        )
    form = BroadcastForm(request.POST if request.method == 'POST' else None, initial=initial)
    if request.method == 'POST' and form.is_valid():
        campaign = preview_broadcast(author=request.user, **form.cleaned_data)
        return redirect('admin-sms-broadcast-report', pk=campaign.pk)

    history = SMSBroadcast.objects.annotate(
        sent_count=Count('recipients', filter=Q(recipients__status=SMSRecipient.Status.SENT)),
        blocked_count=Count('recipients', filter=Q(recipients__status=SMSRecipient.Status.BLOCKED)),
        remaining=Count('recipients', filter=Q(recipients__status__in=[
            SMSRecipient.Status.PENDING, SMSRecipient.Status.SENDING])),
    ).order_by('-pk')
    return render(request, 'admin/sms_broadcasts.html', {
        **admin.site.each_context(request), 'title': 'SMS broadcasts', 'form': form, 'can_send': can_send,
        'history': Paginator(history, 20).get_page(request.GET.get('page')),
    })


@require_http_methods(['GET', 'POST'])
def broadcast_report(request, pk):
    can_send = check_access(request)
    campaign = get_object_or_404(SMSBroadcast, pk=pk)
    counts = broadcast_counts(campaign)
    if request.method == 'POST':
        if campaign.queued_at is None and counts['pending']:
            if not os.environ.get('TEXT_LK_API_KEY'):
                messages.error(request, 'Set TEXT_LK_API_KEY on the backend before sending.')
            elif SMSBroadcast.objects.filter(pk=pk, queued_at__isnull=True).update(queued_at=timezone.now()):
                messages.success(request, 'Broadcast queued. You can leave this page while it sends.')
        return redirect('admin-sms-broadcast-report', pk=pk)

    selected = request.GET.get('status', '')
    recipients = campaign.recipients.order_by('pk')
    if selected in SMSRecipient.Status.values:
        recipients = recipients.filter(status=selected)
    else:
        selected = ''
    return render(request, 'admin/sms_broadcast_report.html', {
        **admin.site.each_context(request), 'title': 'Broadcast report' if campaign.queued_at else 'Preview broadcast',
        'campaign': campaign, 'counts': counts, 'can_send': can_send, 'selected': selected,
        'statuses': SMSRecipient.Status.choices, 'rows': Paginator(recipients, 50).get_page(request.GET.get('page')),
    })
