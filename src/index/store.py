"""Step 6: persistence. Azure Blob (raw docs + graph snapshots) and Azure Cosmos DB
(adjacency lists + telemetry), partitioned by hospital_tenant_id. Falls back to local
files / in-memory when Azure credentials are not configured."""
from __future__ import annotations

import json
import logging
import threading
from collections import deque
from pathlib import Path

import numpy as np

from ..config import settings

log = logging.getLogger(__name__)
PARTITION_KEY = "/hospital_tenant_id"


class LocalStore:
    """File-backed snapshots + bounded in-memory telemetry (jsonl mirrored to disk)."""
    kind = "local"

    def __init__(self):
        self.root = Path(settings.state_dir); self.root.mkdir(parents=True, exist_ok=True)
        self._tel: deque = deque(maxlen=5000)
        self._inc: deque = deque(maxlen=500)
        self._lock = threading.Lock()

    def _tdir(self, tenant: str) -> Path:
        d = self.root / tenant; d.mkdir(parents=True, exist_ok=True); return d

    def save_snapshot(self, tenant: str, graph: dict, chunks: list[dict], vectors: dict[str, tuple[list[str], np.ndarray]]):
        d = self._tdir(tenant)
        (d / "graph.json").write_text(json.dumps(graph))
        (d / "chunks.json").write_text(json.dumps(chunks))
        for name, (ids, mat) in vectors.items():
            np.save(d / f"vec_{name}.npy", mat)
            (d / f"vec_{name}.ids.json").write_text(json.dumps(ids))

    def has_snapshot(self, tenant: str) -> bool:
        return (self._tdir(tenant) / "graph.json").exists()

    def load_snapshot(self, tenant: str):
        d = self._tdir(tenant)
        vecs = {}
        for p in d.glob("vec_*.npy"):
            name = p.stem[4:]
            vecs[name] = (json.loads((d / f"vec_{name}.ids.json").read_text()), np.load(p))
        return json.loads((d / "graph.json").read_text()), json.loads((d / "chunks.json").read_text()), vecs

    # telemetry / incidents
    def put_telemetry(self, item: dict) -> None:
        with self._lock:
            self._tel.append(item)

    def put_incident(self, item: dict) -> None:
        with self._lock:
            self._inc.append(item)

    def telemetry(self, tenant: str | None = None, limit: int = 200) -> list[dict]:
        with self._lock:
            items = [t for t in self._tel if not tenant or t.get("hospital_tenant_id") == tenant]
        return items[-limit:]

    def incidents(self, limit: int = 100) -> list[dict]:
        with self._lock:
            return list(self._inc)[-limit:]


class AzureStore(LocalStore):
    """Mirrors LocalStore writes into Cosmos DB / Blob (best-effort; local copy is the cache)."""
    kind = "azure"

    def __init__(self):
        super().__init__()
        from azure.cosmos import CosmosClient, PartitionKey
        self.cosmos = CosmosClient(settings.cosmos_endpoint, settings.cosmos_key)
        self.db = self.cosmos.create_database_if_not_exists(settings.cosmos_database)
        pk = PartitionKey(path=PARTITION_KEY)
        self.c_graph = self.db.create_container_if_not_exists("graph", partition_key=pk)
        self.c_tel = self.db.create_container_if_not_exists("telemetry", partition_key=pk, default_ttl=7 * 86400)
        self.c_inc = self.db.create_container_if_not_exists("incidents", partition_key=pk)
        self.blob = None
        if settings.blob_connection_string:
            from azure.storage.blob import BlobServiceClient
            self.blob = BlobServiceClient.from_connection_string(settings.blob_connection_string)

    def save_snapshot(self, tenant, graph, chunks, vectors):
        super().save_snapshot(tenant, graph, chunks, vectors)
        try:
            for e in graph["edges"]:
                self.c_graph.upsert_item({"id": e["edge_id"], "hospital_tenant_id": tenant, **e})
            if self.blob:
                cc = self.blob.get_container_client(settings.blob_container)
                cc.upload_blob(f"{tenant}/snapshots/graph.json", json.dumps(graph), overwrite=True)
        except Exception as ex:  # noqa: BLE001
            log.warning("Azure snapshot mirror failed: %s", ex)

    def put_telemetry(self, item):
        super().put_telemetry(item)
        try:
            self.c_tel.upsert_item({"id": item["trace_id"], **item})
        except Exception as ex:  # noqa: BLE001
            log.debug("cosmos telemetry write failed: %s", ex)

    def put_incident(self, item):
        super().put_incident(item)
        try:
            self.c_inc.upsert_item({"id": item["incident_id"], **item})
        except Exception as ex:  # noqa: BLE001
            log.debug("cosmos incident write failed: %s", ex)


_store = None


def get_store() -> LocalStore:
    global _store
    if _store is None:
        if settings.cosmos_endpoint and settings.cosmos_key:
            try:
                _store = AzureStore()
            except Exception as e:  # noqa: BLE001
                log.warning("Azure store unavailable (%s); using local store", e)
        if _store is None:
            _store = LocalStore()
    return _store
