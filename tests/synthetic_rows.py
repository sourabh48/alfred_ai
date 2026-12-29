"""One made-up row in every table that belongs to a person, so a test can check every table without naming each one."""
from datetime import date, datetime, time, timezone
from decimal import Decimal

from django.apps import apps
from django.contrib.auth import get_user_model
from django.core.files.base import ContentFile
from django.db import models

MARK = "zqxmark"  # the made-up text to look for in another person's pages


def _links(model):
    return [field for field in model._meta.concrete_fields if field.is_relation]


def owner_models():
    """{model: path to its person}, parents before children."""
    found, person = {}, get_user_model()
    waiting = [model for model in apps.get_models() if model.__module__.startswith("apps.") and model is not person]
    added = True
    while added:
        added = False
        for model in list(waiting):
            links = _links(model)
            if any(field.related_model in waiting and field.related_model is not model for field in links):
                continue
            waiting.remove(model)
            added = True
            direct = [field.name for field in links if field.related_model is person]
            through = [f"{field.name}__{found[field.related_model]}" for field in links if field.related_model in found]
            if direct or through:
                found[model] = "user" if "user" in direct else (direct + through)[0]
    assert not waiting, waiting
    return found


def _value(field, number):
    if field.choices:
        return next(value for value, _label in field.flatchoices if value not in ("", None))
    for kind, value in ((models.BooleanField, True), (models.JSONField, {}), (models.DateTimeField, datetime(2026, 5, 4, tzinfo=timezone.utc)),
                        (models.DateField, date(2026, 5, 4)), (models.TimeField, time(9)), (models.DecimalField, Decimal("1")),
                        (models.FloatField, 1.0), (models.IntegerField, number), (models.EmailField, f"{MARK}{number}@example.test"),
                        (models.URLField, "https://example.test/")):
        if isinstance(field, kind):
            return value
    return f"{MARK}{number}"[:field.max_length or 40]


def seed(user, number):
    """{model: row}, each with the id `number`, saved without its own save(), so no derived row or background job starts."""
    rows = {}
    for model in owner_models():
        row = model(pk=number)
        for field in model._meta.concrete_fields:
            if field.primary_key:
                continue
            if field.is_relation:
                setattr(row, field.name, user if field.related_model is type(user) else rows.get(field.related_model))
            elif isinstance(field, models.FileField):
                getattr(row, field.name).save(f"{MARK}-{number}.pdf", ContentFile(b"%PDF-1.4 synthetic"), save=False)
            elif not field.has_default() or isinstance(field, (models.CharField, models.TextField)):
                setattr(row, field.attname, _value(field, number))
        row.save_base(raw=True, force_insert=True)
        rows[model] = row
    return rows
