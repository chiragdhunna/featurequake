"""Platforms to test: small ones with known bugs, and real Feast."""

from __future__ import annotations

import contextlib
import importlib.util
import io
import tempfile
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from featurequake.history import Event, Read


class Mini:
    """A tiny feature platform. Each option switches one realistic bug on."""

    def __init__(
        self,
        watermark: bool = False,  # only publish events that happened since the last run
        overwrite: bool = False,  # the last write wins, whatever its event time
        done_first: bool = False,  # record success before the work is finished
        event_time_join: bool = False,  # training ignores when data arrived
    ) -> None:
        self.watermark, self.overwrite = watermark, overwrite
        self.done_first, self.event_time_join = done_first, event_time_join
        self.log: list[Event] = []
        self.online: dict[str, Event] = {}
        self.position = 0  # how much of the log is published
        self.high_water = -1

    def ingest(self, event: Event) -> None:
        self.log.append(event)

    def publish(self, now: int, crash: bool) -> None:
        batch = self.log[self.position :]
        if self.watermark:
            batch = [e for e in self.log if e.happened > self.high_water]
        done = batch[: len(batch) // 2] if crash else batch
        for e in done:
            old = self.online.get(e.entity)
            newer = old is None or (e.happened, e.value) >= (old.happened, old.value)
            if self.overwrite or newer:
                self.online[e.entity] = e
        if not crash or self.done_first:
            self.position, self.high_water = len(self.log), now

    def read(self, entity: str, now: int) -> int | None:
        e = self.online.get(entity)
        return e.value if e else None

    def training(self, reads: list[Read]) -> list[int | None]:
        out = []
        for r in reads:
            rows = [
                e
                for e in self.log
                if e.entity == r.entity
                and e.happened <= r.now
                and (self.event_time_join or e.now <= r.now)
            ]
            out.append(max(rows, key=lambda e: (e.happened, e.value)).value if rows else None)
        return out

    def close(self) -> None:
        pass


class Feast:
    """Real Feast with its local file and SQLite stores."""

    def __init__(self, incremental: bool, arrival_filter: bool) -> None:
        from feast import Entity, FeatureStore, FeatureView, Field, FileSource, ValueType
        from feast.data_format import ParquetFormat
        from feast.infra.offline_stores.dask import DaskOfflineStoreConfig
        from feast.infra.online_stores.sqlite import SqliteOnlineStoreConfig
        from feast.repo_config import RegistryConfig, RepoConfig
        from feast.types import Int64

        self.incremental, self.arrival_filter = incremental, arrival_filter
        self.tmp = tempfile.TemporaryDirectory(prefix="featurequake-", ignore_cleanup_errors=True)
        folder = Path(self.tmp.name)
        self.file = folder / "events.parquet"
        self.zero = datetime.now(UTC).replace(second=0, microsecond=0) - timedelta(days=2)
        self.rows: list[dict[str, Any]] = []
        self._save()
        self.store = FeatureStore(
            config=RepoConfig(
                project="quake",
                provider="local",
                registry=RegistryConfig(path=str(folder / "registry.db"), cache_ttl_seconds=0),
                online_store=SqliteOnlineStoreConfig(path=str(folder / "online.db")),
                offline_store=DaskOfflineStoreConfig(),
                entity_key_serialization_version=3,
            )
        )
        source = FileSource(
            path=str(self.file),
            file_format=ParquetFormat(),
            timestamp_field="event_timestamp",
            created_timestamp_column="created",
        )
        self.store.apply(
            [
                user := Entity(name="user", join_keys=["user"], value_type=ValueType.STRING),
                FeatureView(
                    name="stats",
                    entities=[user],
                    ttl=timedelta(days=365),
                    schema=[Field(name="value", dtype=Int64)],
                    source=source,
                ),
            ]
        )

    def _time(self, minute: int) -> datetime:
        return self.zero + timedelta(minutes=minute)

    def _save(self) -> None:
        import pandas as pd

        # A placeholder user keeps the column types right before the first event.
        first = {"user": "-", "value": 0, "event_timestamp": self.zero, "created": self.zero}
        pd.DataFrame([first, *self.rows]).to_parquet(self.file)

    def ingest(self, event: Event) -> None:
        self.rows.append(
            {
                "user": event.entity,
                "value": event.value,
                "event_timestamp": self._time(event.happened),
                "created": self._time(event.now),
            }
        )

    def publish(self, now: int, crash: bool) -> None:
        self._save()
        online = type(self.store._get_provider().online_store)
        real, fired = online.online_write_batch, []

        def die(*args: Any, **kwargs: Any) -> None:
            fired.append(True)
            raise ConnectionError("injected crash")

        if crash:  # the job dies when it reaches the online store
            online.online_write_batch = die
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                if self.incremental:
                    self.store.materialize_incremental(end_date=self._time(now))
                else:
                    self.store.materialize(self.zero, self._time(now))
        except Exception:
            if not fired:
                raise
        finally:
            online.online_write_batch = real

    def read(self, entity: str, now: int) -> int | None:
        got = self.store.get_online_features(["stats:value"], [{"user": entity}]).to_dict()
        return got["value"][0]

    def training(self, reads: list[Read]) -> list[int | None]:
        import pandas as pd

        if not reads:
            return []
        self._save()
        frame = pd.DataFrame(
            {
                "user": [r.entity for r in reads],
                "event_timestamp": [self._time(r.now) for r in reads],
                "n": range(len(reads)),
            }
        )
        options = {"filter_by_created_timestamp": True} if self.arrival_filter else {}
        got = self.store.get_historical_features(frame, ["stats:value"], **options).to_df()
        values = got.sort_values("n")["value"]
        return [None if pd.isna(v) else int(v) for v in values]

    def close(self) -> None:
        self.tmp.cleanup()


PLATFORMS: dict[str, tuple[str, Callable[[], Any]]] = {
    "correct": ("Bundled platform, no bugs", Mini),
    "watermark": ("Skips events older than the last run", lambda: Mini(watermark=True)),
    "last-write-wins": ("Ignores event time when writing", lambda: Mini(overwrite=True)),
    "marks-done-early": ("Records success before finishing", lambda: Mini(done_first=True)),
    "event-time-join": ("Training ignores arrival time", lambda: Mini(event_time_join=True)),
    "feast-incremental": ("Feast, materialize_incremental", lambda: Feast(True, False)),
    "feast-full": ("Feast, materialize the full range", lambda: Feast(False, False)),
    "feast-full-arrival": (
        "Feast, full range and arrival-time filter",
        lambda: Feast(False, True),
    ),
}


def make(name: str) -> Callable[[], Any]:
    """A bundled platform, or ``file.py:ClassName`` for your own."""
    if name in PLATFORMS:
        if name.startswith("feast") and importlib.util.find_spec("feast") is None:
            raise ValueError(f"{name} needs Feast: uv sync --extra feast")
        return PLATFORMS[name][1]
    file, _, cls = name.rpartition(":")
    if not file or not Path(file).is_file():
        raise ValueError(f"unknown platform {name!r}; try 'featurequake list' or file.py:ClassName")
    spec = importlib.util.spec_from_file_location("featurequake_platform", file)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    if not hasattr(module, cls):
        raise ValueError(f"{file} has no {cls}")
    return getattr(module, cls)
