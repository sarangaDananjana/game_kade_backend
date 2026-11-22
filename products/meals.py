"""Canonical meal identifiers used by the catalogue, schedules, and checkout."""

MEAL_CHOICES = (('breakfast', 'Breakfast'), ('lunch', 'Lunch'), ('dinner', 'Dinner'))
PRODUCT_MEAL_CHOICES = MEAL_CHOICES + (('all', 'All meals'),)


def validate_meal(value):
    from rest_framework.exceptions import ValidationError
    if value not in dict(MEAL_CHOICES):
        raise ValidationError({'meal': 'Choose breakfast, lunch, or dinner.'})
    return value


def product_matches_meal(product, meal):
    return product.meal in (meal, 'all')
