"""Cliente de solo lectura para el catálogo externo de archivos."""
import json
import os
import re
import time
from pathlib import Path, PurePosixPath
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from .domain import AppError, ROOT, read_json


def normalize_external_path(value):
    if not isinstance(value, str):
        raise AppError("El endpoint devolvió una ruta no válida.", 502)
    value = re.sub(r"/+", "/", value.strip().replace("\\", "/")).strip("/")
    parts = PurePosixPath(value).parts
    if not value or any(part in ("", ".", "..") for part in parts):
        raise AppError("El endpoint devolvió una ruta insegura o vacía.", 502)
    return "/".join(parts)


class ExternalFileCatalog:
    def __init__(self, config_path=None, opener=urlopen, cache_seconds=30):
        self.config_path = Path(config_path or ROOT / "config" / "file_explorer.json")
        self.opener = opener
        self.cache_seconds = cache_seconds
        self._cached = None
        self._cached_at = 0.0

    def _config(self):
        if self.config_path.exists():
            config = read_json(self.config_path)
        else:
            config = {}
        endpoint = os.environ.get("ANTIJIRA_FILE_ENDPOINT", config.get("endpoint", ""))
        timeout = config.get("timeout_seconds", 10)
        headers = config.get("headers", {})
        if type(timeout) not in (int, float) or not 1 <= timeout <= 60 or not isinstance(headers, dict) or any(not isinstance(k, str) or not isinstance(v, str) for k, v in headers.items()):
            raise AppError("La configuración del endpoint de archivos no es válida.", 503)
        if isinstance(endpoint, str) and endpoint.startswith(("http://", "https://")):
            return {"mode": "http", "endpoint": endpoint, "timeout": timeout, "headers": headers}
        source_file = config.get("source_file", "")
        if isinstance(source_file, str) and source_file.strip():
            base = self.config_path.parent.resolve()
            source = (base / source_file).resolve()
            if base not in source.parents or source.suffix.lower() != ".json" or not source.is_file():
                raise AppError("El archivo local configurado para el explorador no es válido.", 503)
            return {"mode": "file", "source": source}
        raise AppError("Configura endpoint o source_file en config/file_explorer.json.", 503)

    def items(self, force=False):
        if not force and self._cached is not None and time.monotonic() - self._cached_at < self.cache_seconds:
            return self._cached
        config = self._config()
        try:
            if config["mode"] == "file":
                raw = config["source"].read_bytes()
            else:
                request = Request(config["endpoint"], headers={"Accept": "application/json", **config["headers"]})
                with self.opener(request, timeout=config["timeout"]) as response:
                    raw = response.read(10 * 1024 * 1024 + 1)
        except (HTTPError, URLError, OSError, TimeoutError) as exc:
            raise AppError("No fue posible consultar la fuente configurada de archivos.", 502) from exc
        if len(raw) > 10 * 1024 * 1024:
            raise AppError("La respuesta del endpoint de archivos excede el tamaño permitido.", 502)
        try:
            payload = json.loads(raw.decode("utf-8-sig"))
        except (ValueError, UnicodeDecodeError) as exc:
            raise AppError("El endpoint de archivos devolvió una respuesta JSON inválida.", 502) from exc
        if not isinstance(payload, list):
            raise AppError("El endpoint de archivos debe devolver la lista observada de name, path y type.", 502)
        items, seen = [], set()
        for source in payload:
            if not isinstance(source, dict) or not isinstance(source.get("name"), str) or not source["name"].strip() or "path" not in source or "type" not in source:
                raise AppError("El endpoint de archivos no cumple el contrato name, path y type.", 502)
            path = normalize_external_path(source["path"])
            if path in seen:
                raise AppError(f"El endpoint repitió la ruta {path}.", 502)
            seen.add(path)
            items.append({"name": source["name"].strip(), "path": path,
                          "type": "folder" if source["type"] == "folder" else "file"})
        self._cached, self._cached_at = items, time.monotonic()
        return items

    def tree(self, force=False):
        items = self.items(force)
        nodes = {item["path"]: {**item, "children": []} for item in items}
        roots = []
        for item in items:
            node = nodes[item["path"]]
            parent = item["path"].rsplit("/", 1)[0] if "/" in item["path"] else ""
            if parent in nodes and nodes[parent]["type"] == "folder":
                nodes[parent]["children"].append(node)
            else:
                roots.append(node)
        def order(node):
            node["children"].sort(key=lambda child: (child["type"] != "folder", child["name"].casefold()))
            for child in node["children"]:
                order(child)
        roots.sort(key=lambda node: (node["type"] != "folder", node["name"].casefold()))
        for root in roots:
            order(root)
        return roots
