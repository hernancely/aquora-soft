import os

from django import template
from django.contrib.staticfiles import finders
from django.templatetags.static import static as static_url

register = template.Library()


@register.simple_tag
def static_v(path):
    """{% static %} plus a ?v=<mtime> query string, so a browser that already
    cached the old file fetches the new one as soon as it's saved -- no manual
    hard-refresh or cache-clearing needed. The version changes automatically
    on every edit since it's read straight off the file's mtime, not hand-bumped."""
    url = static_url(path)
    found = finders.find(path)
    if not found:
        return url
    try:
        version = int(os.path.getmtime(found))
    except OSError:
        return url
    return f'{url}?v={version}'


@register.filter
def cop(value):
    """Format a number as Colombian pesos: $49.100 (dot as thousands separator)."""
    try:
        value = round(float(value))
    except (TypeError, ValueError):
        return value
    return f'${value:,.0f}'.replace(',', '.')


@register.filter
def miles(value):
    try:
        value = round(float(value))
    except (TypeError, ValueError):
        return value
    return f'{value:,.0f}'.replace(',', '.')


@register.simple_tag
def sort_next(orden, field):
    """Next ?orden= value for clicking a sortable column header: asc -> desc -> asc."""
    return f'-{field}' if orden == field else field


@register.simple_tag
def sort_arrow(orden, field):
    if orden == field:
        return '▲'
    if orden == f'-{field}':
        return '▼'
    return ''
