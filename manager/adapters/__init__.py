"""OS adapters (real Linux + deterministic fake for tests)."""
from .base import AdapterError, SystemAdapter
from .fake import FakeAdapter
from .linux import LinuxAdapter, update_etc_hosts

__all__ = ["AdapterError", "SystemAdapter", "LinuxAdapter", "FakeAdapter", "update_etc_hosts"]
