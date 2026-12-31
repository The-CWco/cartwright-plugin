"""The record of prepared operations, kept on this computer.

Each one holds its idempotency key and exact request, saved before anything is
sent, so a lost answer is retried with the same key and never sent as new.
"""

import json
import os
import tempfile
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

from store_api import StoreError

try:
    import fcntl
except ImportError:  # Windows
    fcntl = None
    import msvcrt

SEND_WITHIN = 15 * 60
# The store forgets a key after 30 days; a resend after that would run twice.
RESEND_WITHIN = 25 * 24 * 3600
KEEP = 30 * 24 * 3600


class Journal:
    def __init__(self, folder):
        if not folder or not Path(folder).is_absolute():
            raise StoreError("Claude Code gave this plugin no data folder, so nothing can be prepared safely.")
        self.folder = Path(folder) / "operations"

    @contextmanager
    def locked(self):
        """One session at a time, so none acts on a record another is changing."""
        self.folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        with open(self.folder / "lock", "a+b") as file:
            if fcntl:
                fcntl.flock(file, fcntl.LOCK_EX)
            else:
                file.seek(0)
                try:
                    msvcrt.locking(file.fileno(), msvcrt.LK_LOCK, 1)
                except OSError:
                    raise StoreError("Another session is sending a change. Nothing was sent; try again.") from None
            try:
                yield
            finally:
                if not fcntl:
                    file.seek(0)
                    msvcrt.locking(file.fileno(), msvcrt.LK_UNLCK, 1)

    def create(self, **fields):
        """A new operation. It replaces unsent ones for the same thing, so only the last can be sent."""
        self._purge()
        for earlier in self._matching("prepared", fields["store"], fields["kind"], fields["targets"]):
            self.save(dict(earlier, state="replaced"))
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
            return self._read(self.folder / f"{uuid.UUID(operation)}.json")
        except (ValueError, OSError):
            raise StoreError("No such operation. Prepare it first.") from None

    def mark_asked(self, operation):
        """The guard's note that it put this operation's approval question."""
        self._asked(operation).parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        self._asked(operation).touch()

    def take_asked(self, operation):
        """Whether the guard asked since the last send. One question covers one send."""
        try:
            self._asked(operation).unlink()
        except FileNotFoundError:
            return False
        return True

    def _asked(self, operation):
        return self.folder / f"{uuid.UUID(operation)}.asked"

    @staticmethod
    def _read(path):
        record = json.loads(path.read_text(encoding="utf-8"))
        # 0.4.0 saved a refund the gateway was still working on as finished.
        if (record["state"] == "done" and record["kind"] == "issue_refund"
                and record.get("result", {}).get("refund", {}).get("status") == "pending"):
            record["state"] = "sent"
        return record

    def unfinished(self, store, kind, targets):
        """A sent operation on any of ``targets`` that has not ended."""
        return next(self._matching("sent", store, kind, targets), None)

    def _matching(self, state, store, kind, targets):
        for record in self._records():
            if (record["state"] == state and record["store"] == store and record["kind"] == kind
                    and set(record["targets"]) & set(targets)):
                yield record

    def _records(self):
        for path in sorted(self.folder.glob("*.json")) if self.folder.is_dir() else ():
            try:
                yield self._read(path)
            except FileNotFoundError:
                continue  # another session just cleared it
            except ValueError:
                raise StoreError(f"The operation record {path.name} is damaged. The user must look at it.") from None

    def _purge(self):
        for record in self._records():
            if record["state"] != "sent" and time.time() - record["created"] > KEEP:
                for suffix in ("json", "asked"):
                    try:
                        (self.folder / f"{record['id']}.{suffix}").unlink()
                    except FileNotFoundError:
                        pass
