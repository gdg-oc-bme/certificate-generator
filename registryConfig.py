"""Explicit optional desktop configuration; importing this module reads no settings."""
from dataclasses import dataclass, field
import re
from urllib.parse import urlsplit

from registryTransport import RegistryError


@dataclass(frozen=True, repr=False)
class RegistryConfig:
    project_url: str
    publishable_key: str = field(repr=False)

    def __post_init__(self):
        try:
            url = urlsplit(self.project_url)
            valid = (url.scheme == 'https' and url.hostname and not url.username and not url.password
                     and url.path in ('', '/') and not url.query and not url.fragment
                     and not re.search(r'[\s\\?#]', self.project_url)
                     and url.port != 0 and re.fullmatch(r'[A-Za-z0-9.-]+', url.hostname))
            key_ok = isinstance(self.publishable_key, str) and re.fullmatch(
                r'sb_publishable_[A-Za-z0-9_-]+', self.publishable_key)
        except (ValueError, TypeError, AttributeError):
            valid = key_ok = False
        if not valid or not key_ok:
            raise RegistryError('configuration')
        object.__setattr__(self, 'project_url', self.project_url.rstrip('/'))

    def __repr__(self):
        return 'RegistryConfig(<redacted>)'

    @classmethod
    def from_environment(cls, mapping):
        """Call explicitly with os.environ or a test mapping. Never reads .env files."""
        return cls(mapping.get('REGISTRY_PROJECT_URL', ''), mapping.get('REGISTRY_PUBLISHABLE_KEY', ''))

    @property
    def auth_url(self):
        return self.project_url + '/auth/v1'

    @property
    def edge_url(self):
        return self.project_url + '/functions/v1/registry-v1'
