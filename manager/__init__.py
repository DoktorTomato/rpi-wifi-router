"""Router config manager: core pipeline, storage, runtime, adapters, and IPC."""
from .ipc.client import ManagerClient

__all__ = ["ManagerClient"]
