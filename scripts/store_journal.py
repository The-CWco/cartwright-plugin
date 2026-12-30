"""The record of prepared operations, kept on this computer.

Each one holds its idempotency key and exact request, saved before anything is
sent, so a lost answer is retried with the same key and never sent as new.
"""

import json
import os
import tempfile
import time
import uuid
from pathlib import Path

from store_api import StoreError

SEND_WITHIN = 15 * 60
# The store forgets a key after 30 days; a resend after that would run twice.
RESEND_WITHIN = 25 * 24 * 3600
KEEP = 30 * 24 * 3600


class Journal:
    def __init__(self, folder):
        if not folder:
            raise StoreError("Claude Code gave this plugin no data folder, so nothing can be prepared safely.")
        self.folder = Path(folder) / "operations"

    def create(self, **fields):
        self.folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        self._purge()
        operation = str(uuid.uuid4())
        record = dict(fields, id=operation, key=f"agent:{operation}", state="prepared", created=time.time())
        self.save(record)
        return record

    def save(self, record):
        handle, temporary = tempfile.mkstemp(dir=str(self.folder), suffix=".tmp")
        try:
            with os.fdopen(handle, "w", encoding="utf-8") as file:
                json.dump(record, file)
                file.flush()
                os.fsync(file.fileno())
            os.replace(temporary, str(self.folder / f"{record['id']}.json"))
        except BaseException:
            if os.path.exists(temporary):
                os.unlink(temporary)
            raise

    def load(self, operation):
        try:
            name = str(uuid.UUID(operation))
            return json.loads((self.folder / f"{name}.json").read_text(encoding="utf-8"))
        except (ValueError, OSError):
            raise StoreError("No such operation. Prepare it first.") from None

    def unfinished(self, store, kind, targets):
        """A sent operation on any of ``targets`` whose outcome is unknown."""
        for record in self._records():
            if (record["state"] == "sent" and record["store"] == store and record["kind"] == kind
                    and set(record["targets"]) & set(targets)):
                return record
        return None

    def _records(self):
        for path in sorted(self.folder.glob("*.json")) if self.folder.is_dir() else ():
            try:
                yield json.loads(path.read_text(encoding="utf-8"))
            except FileNotFoundError:
                continue  # another session just cleared it
            except ValueError:
                raise StoreError(f"The operation record {path.name} is damaged. The user must look at it.") from None

    def _purge(self):
        for record in self._records():
            if record["state"] != "sent" and time.time() - record["created"] > KEEP:
                try:
                    (self.folder / f"{record['id']}.json").unlink()
                except FileNotFoundError:
                    pass
