"""Validated model-output checkpoints; provider dispatch is never assumed exactly once."""

from copy import deepcopy
import hashlib
import json
from threading import RLock


PIPELINE_VERSION = "claims-v3-adaptive-checkpoints"


class CheckpointError(RuntimeError):
    """Stop model work when durable progress can no longer be written."""


class Checkpoints:
    def __init__(self, data=None, save=None):
        self.data = deepcopy(data or {})
        self.save = save
        self.lock = RLock()
        self.reused = []

    def update(self, **values):
        with self.lock:
            self.data.update(deepcopy(values))
            self._save()

    def _save(self):
        if self.save:
            try:
                self.save(deepcopy(self.data))
            except Exception as error:
                raise CheckpointError("Checkpoint storage unavailable or worker lease lost") from error

    def record_metric(self, metric):
        with self.lock:
            self.data.setdefault("metrics", []).append(deepcopy(metric))
            self._save()

    def output(self, role, route, schema, messages, invoke, validate):
        identity = json.dumps([PIPELINE_VERSION, route.public(), schema.model_json_schema(), messages], sort_keys=True)
        key = hashlib.sha256(identity.encode()).hexdigest()
        with self.lock:
            saved = self.data.get("outputs", {}).get(role)
        if saved and saved["key"] == key:
            output = schema.model_validate(saved["output"])
            validate(output)  # Recheck against this run's original sources.
            self.reused.append(role)
            return output
        # A crash here leaves a pending dispatch. Recovery requires an explicit
        # retry: the provider may have accepted the call before the process died.
        with self.lock:
            self.data.setdefault("pending", {})[role] = key
            self._save()
        try:
            output = schema.model_validate_json(invoke(messages))
            validate(output)
        except CheckpointError:
            raise
        except Exception:
            with self.lock:
                self.data["pending"].pop(role, None)
                self._save()
            raise
        with self.lock:
            self.data.setdefault("outputs", {})[role] = {"key": key, "output": output.model_dump()}
            self.data["pending"].pop(role, None)
            self._save()
        return output
