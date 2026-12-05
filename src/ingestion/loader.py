"""Step 1 (a): load clinical PDFs, DOCX SOPs, FHIR/JSON, md/txt from Azure Blob or local disk."""
from __future__ import annotations

import io
import json
import logging
from dataclasses import dataclass
from pathlib import Path

from ..config import settings

log = logging.getLogger(__name__)


@dataclass
class Document:
    doc_id: str
    text: str
    source: str
    tenant_id: str


def _pdf(data: bytes) -> str:
    from pypdf import PdfReader
    return "\n\n".join((p.extract_text() or "") for p in PdfReader(io.BytesIO(data)).pages)


def _docx(data: bytes) -> str:
    import docx
    d = docx.Document(io.BytesIO(data))
    out = []
    for p in d.paragraphs:
        if p.style.name.lower().startswith("heading"):
            out.append(f"\n## {p.text}")
        elif p.text.strip():
            out.append(p.text)
    for t in d.tables:
        for row in t.rows:
            out.append("| " + " | ".join(c.text for c in row.cells) + " |")
    return "\n".join(out)


def _fhir(data: bytes) -> str:
    """Flatten a FHIR Bundle/resource into sectioned text (one section per resource)."""
    obj = json.loads(data)
    entries = [e.get("resource", e) for e in obj.get("entry", [])] if obj.get("resourceType") == "Bundle" else [obj]
    out: list[str] = []

    def walk(o, acc):
        if isinstance(o, dict):
            for k, v in o.items():
                if k in ("text", "display", "value") and isinstance(v, str):
                    acc.append(v if v.endswith(".") else v + ".")
                else:
                    walk(v, acc)
        elif isinstance(o, list):
            for i in o:
                walk(i, acc)

    for r in entries:
        acc: list[str] = []
        walk(r, acc)
        out.append(f"## {r.get('resourceType', 'Resource')} {r.get('id', '')}\n" + "\n".join(acc))
    return "# FHIR Bundle\n" + "\n\n".join(out)


def parse_bytes(name: str, data: bytes) -> str:
    ext = Path(name).suffix.lower()
    if ext == ".pdf":
        return _pdf(data)
    if ext == ".docx":
        return _docx(data)
    if ext == ".json":
        return _fhir(data)
    return data.decode("utf-8", errors="replace")


def load_local(directory: Path | None = None) -> list[Document]:
    directory = Path(directory or settings.data_dir)
    docs = []
    for p in sorted(directory.iterdir()):
        if p.suffix.lower() in {".pdf", ".docx", ".json", ".md", ".txt"}:
            docs.append(Document(p.stem, parse_bytes(p.name, p.read_bytes()), str(p), settings.hospital_tenant_id))
    return docs


def load_blob() -> list[Document]:
    from azure.storage.blob import BlobServiceClient  # optional dependency
    svc = BlobServiceClient.from_connection_string(settings.blob_connection_string)
    cont = svc.get_container_client(settings.blob_container)
    docs = []
    for b in cont.list_blobs(name_starts_with=f"{settings.hospital_tenant_id}/"):
        data = cont.download_blob(b.name).readall()
        docs.append(Document(Path(b.name).stem, parse_bytes(b.name, data), f"blob://{b.name}", settings.hospital_tenant_id))
    return docs


def load_documents() -> list[Document]:
    if settings.blob_connection_string:
        try:
            docs = load_blob()
            if docs:
                return docs
        except Exception as e:  # noqa: BLE001
            log.warning("Blob load failed (%s); falling back to local corpus", e)
    return load_local()
