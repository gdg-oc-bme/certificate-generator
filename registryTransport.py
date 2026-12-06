"""Bounded JSON transport. No retries; callers decide operation outcome semantics."""
from dataclasses import dataclass, field
import json
import math
import re
import time

import requests


class RegistryError(Exception):
    """Safe diagnostic fields only. ambiguous means reconcile before retrying."""
    def __init__(self, category, code=None, status=None, request_id=None, *, ambiguous=False,
                 side_effect_possible=False):
        self.category = category
        self.code = code if isinstance(code, str) and re.fullmatch(r'[A-Z][A-Z0-9_]{0,63}', code) else None
        self.status = status
        self.request_id = request_id if isinstance(request_id, str) and re.fullmatch(
            r'[0-9a-fA-F-]{36}', request_id) else None
        self.ambiguous = ambiguous
        self.side_effect_possible = side_effect_possible or ambiguous
        super().__init__(f'Registry {category}' + (f' ({self.code})' if self.code else ''))


@dataclass(frozen=True)
class Response:
    status: int
    data: object = field(repr=False)
    request_id: str | None = field(default=None, repr=False)


def _pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('duplicate key')
        result[key] = value
    return result


def _finite_float(value):
    result = float(value)
    if not math.isfinite(result):
        raise ValueError('nonfinite')
    return result


class RequestsTransport:
    """TLS verified, no redirects/environment auth/proxies/retries.

    The elapsed budget is checked before/after request and between streamed chunks.
    DNS and blocking socket calls cannot be interrupted by that check; connect/read
    timeouts are per wait, not a strict absolute deadline. At most one bounded
    chunk beyond max_bytes is received, never an unbounded buffered response.
    """
    def __init__(self, *, session=None, max_bytes=2 * 1024 * 1024, budget=30,
                 clock=time.monotonic):
        if type(max_bytes) is not int or max_bytes < 1 or not math.isfinite(budget) or budget <= 0:
            raise RegistryError('configuration')
        self._session = session if session is not None else requests.Session()
        self._session.trust_env = False
        self._max_bytes, self._budget, self._clock = max_bytes, budget, clock

    def request(self, method, url, *, headers, body=None):
        raw = None
        start = self._clock()
        def check_time():
            if self._clock() - start > self._budget:
                raise RegistryError('timeout')
        try:
            # Serialization fails locally before a network request.
            encoded = None if body is None else json.dumps(body, ensure_ascii=False, allow_nan=False).encode('utf-8')
            if encoded is not None and len(encoded) > 2 * 1024 * 1024:
                raise RegistryError('invalid_request')
            raw = self._session.request(method, url, headers=headers, data=encoded,
                                        timeout=(5, 15), verify=True, allow_redirects=False, stream=True)
            check_time()
            if 300 <= raw.status_code < 400:
                raise RegistryError('unexpected_response', status=raw.status_code)
            chunks, size = [], 0
            for chunk in raw.iter_content(chunk_size=8192):
                check_time()
                size += len(chunk)
                if size > self._max_bytes:
                    raise RegistryError('malformed_response', status=raw.status_code)
                chunks.append(chunk)
            check_time()
            payload = b''.join(chunks)
            data = None if not payload else json.loads(payload.decode('utf-8'), object_pairs_hook=_pairs,
                parse_float=_finite_float,
                parse_constant=lambda _: (_ for _ in ()).throw(ValueError('nonfinite')))
            return Response(raw.status_code, data, raw.headers.get('X-Request-ID'))
        except RegistryError:
            raise
        except requests.Timeout:
            raise RegistryError('timeout') from None
        except requests.RequestException:
            raise RegistryError('connectivity') from None
        except (ValueError, TypeError, UnicodeError, RecursionError):
            raise RegistryError('malformed_response' if raw is not None else 'invalid_request',
                                status=raw.status_code if raw is not None else None) from None
        finally:
            if raw is not None:
                raw.close()
