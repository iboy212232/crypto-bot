"""SolArchive adapter (free, public Parquet + index.json)."""

import json
from urllib.request import urlopen
from urllib.error import HTTPError, URLError

from ..contracts import SourceDescriptor
from ..source_status import SourceStatus


class SolArchiveAdapter:
    BASE_URL = "https://data.solarchive.org"

    def __init__(self, data_dir=None, http_get=None):
        self.data_dir = data_dir
        self._http_get = http_get or self._default_get

    def _default_get(self, url):
        with urlopen(url, timeout=30) as resp:
            return resp.status, dict(resp.headers), resp.read()

    def describe(self):
        return SourceDescriptor(
            source_id="solarchive",
            source_name="SolArchive",
            source_type="archive",
            dataset_types=["transactions", "accounts", "tokens"],
            access_tier="free",
            license="CC-BY-4.0",
            attribution_required=True,
            documentation_url="https://solarchive.org/",
            adapter_version="0.1.0",
            notes="Transactions available only 2020-10..2022-03 and 2025-11..2025-12 per audit; accounts/tokens 2020-10..2025-12.",
        )

    def check_access(self):
        try:
            status, headers, body = self._http_get(f"{self.BASE_URL}/index.json")
            if status == 200:
                return SourceStatus(True, "ok", "index reachable", http_status=status)
            return SourceStatus(False, "unavailable", f"HTTP {status}", http_status=status)
        except Exception as e:
            return SourceStatus(False, "error", str(e))

    def _index_url(self, dataset, partition):
        return f"{self.BASE_URL}/{dataset}/{partition}/index.json"

    def plan(self, request):
        dataset = request.dataset_type
        partitions = []
        status = "PLANNED"
        message = ""
        if request.filters.get("partitions"):
            partitions = list(request.filters["partitions"])
            return {
                "source_id": "solarchive",
                "dataset_type": dataset,
                "partitions": partitions[:request.max_partitions],
                "max_records": request.max_records,
                "max_bytes": request.max_bytes,
                "status": status,
                "message": "partitions provided by caller",
            }
        if getattr(request, "allow_network", False) and self._http_get is not None:
            try:
                url = "{}/{}".format(self.BASE_URL, dataset) + "/index.json"
                st, headers, body = self._http_get(url)
                if st != 200:
                    status = "NO_DATA"
                    message = "index HTTP {}".format(st)
                else:
                    try:
                        idx = json.loads(body.decode("utf-8") if isinstance(body, (bytes, bytearray)) else body)
                    except Exception:
                        idx = None
                    if isinstance(idx, dict):
                        for key in ("partitions", "days", "items", "files"):
                            if isinstance(idx.get(key), list):
                                partitions = idx[key]
                                break
                    elif isinstance(idx, list):
                        partitions = idx
                    if not partitions:
                        status = "NO_DATA"
                        message = "index parsed but no partitions found"
            except Exception as e:
                status = "SOURCE_ERROR"
                message = str(e)
        else:
            status = "DRY_RUN"
            message = "network disabled; supply partitions via filters"
        return {
            "source_id": "solarchive",
            "dataset_type": dataset,
            "partitions": partitions[:request.max_partitions],
            "max_records": request.max_records,
            "max_bytes": request.max_bytes,
            "status": status,
            "message": message,
        }

    def fetch_partition(self, partition, request):
        url = partition.get("url") if isinstance(partition, dict) else None
        if not url:
            return None, "NO_URL"
        status, headers, body = self._http_get(url)
        if status != 200:
            return None, f"HTTP_{status}"
        if len(body) > request.max_bytes:
            return None, "TOO_LARGE"
        return body, "OK"

    def parse_partition(self, raw, partition):
        # Return list of NormalizedRecord envelope from index.json content.
        try:
            idx = json.loads(raw.decode("utf-8") if isinstance(raw, (bytes, bytearray)) else raw)
        except Exception:
            return []
        files = idx.get("files") if isinstance(idx, dict) else None
        if not isinstance(files, list):
            return []
        out = []
        for f in files:
            out.append({
                "file": f.get("file") or f.get("name"),
                "size": f.get("size"),
                "checksum": f.get("checksum") or f.get("md5") or f.get("sha256"),
            })
        return out
