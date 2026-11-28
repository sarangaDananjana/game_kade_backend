from rest_framework import serializers

from .phone_numbers import is_placeholder_mobile_number, normalize_mobile_number
from .utils import should_bypass_otp_sms


class PhoneInput(serializers.Serializer):
    phone_number = serializers.CharField(max_length=32)

    def validate_phone_number(self, value):
        try:
            return normalize_mobile_number(value)
        except ValueError as error:
            raise serializers.ValidationError(str(error)) from None


class SendOTPInput(PhoneInput):
    name = serializers.CharField(max_length=255, required=False, allow_blank=True, allow_null=True)
    role = serializers.ChoiceField(choices=['customer', 'rider'], default='customer')

    def validate_phone_number(self, value):
        phone = super().validate_phone_number(value)
        if is_placeholder_mobile_number(phone) and not should_bypass_otp_sms(phone):
            raise serializers.ValidationError('This number looks like a placeholder. Enter your own mobile number.')
        return phone


class VerifyOTPInput(PhoneInput):
    otp_code = serializers.RegexField(
        r'^[0-9]{6}$', min_length=6, max_length=6,
        error_messages={
            'invalid': 'Enter the six-digit OTP.',
            'min_length': 'Enter the six-digit OTP.',
            'max_length': 'Enter the six-digit OTP.',
        },
    )


class ProfileInput(serializers.Serializer):
    name = serializers.CharField(max_length=255, required=False, allow_blank=True, allow_null=True)
