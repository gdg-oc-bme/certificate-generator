"""Compare SQL timestamp instants without changing authoritative wire strings."""
from datetime import datetime,timezone
import re


def instant(value):
    if (not isinstance(value,str) or not re.fullmatch(
        r'[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])',value)):
        raise ValueError('Invalid aware registry timestamp')
    parsed=datetime.fromisoformat(value.replace('Z','+00:00'))
    if parsed.tzinfo is None or parsed.utcoffset() is None:raise ValueError('Timezone required')
    return parsed.astimezone(timezone.utc)


def same_instant(left,right):return instant(left)==instant(right)
