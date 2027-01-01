"""Per-user in-memory state. Without a known user, access fails instead of sharing data."""
from collections.abc import MutableMapping
from contextvars import ContextVar
import copy

current_uid: ContextVar[int] = ContextVar("shibl_uid")


class PerUser(MutableMapping):
    def __init__(self, initial=None, shared=False):
        self.initial, self.shared, self.data = initial or {}, shared, {}

    def _mine(self):
        uid = current_uid.get(0) if self.shared else current_uid.get()
        if uid not in self.data:
            self.data[uid] = copy.deepcopy(self.initial)
        return self.data[uid]

    def _view(self):  # shared=True: externally bridged candles (user 0) are readable by all
        return {**self.data.get(0, {}), **self._mine()} if self.shared else self._mine()

    def __getitem__(self, key): return self._view()[key]
    def __setitem__(self, key, value): self._mine()[key] = value
    def __delitem__(self, key): del self._mine()[key]
    def __iter__(self): return iter(self._view())
    def __len__(self): return len(self._view())
    def drop(self, uid): self.data.pop(uid, None)
