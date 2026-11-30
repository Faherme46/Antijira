"""Generación segura de comandos para el procedimiento SCP configurado."""
import json
import os
import re
from pathlib import Path, PurePosixPath

from .domain import AppError, ROOT
from .file_catalog import normalize_external_path


class ScpCommandBuilder:
    def __init__(self, config_path=None):
        self.config_path = Path(config_path or ROOT / "config" / "file_transfer.json")

    @staticmethod
    def _quoted(value):
        if not isinstance(value, str) or not value or any(char in value for char in ("\x00", "\r", "\n")):
            raise AppError("La configuración SCP contiene un valor inseguro.", 503)
        escaped = value.replace("\\", "\\\\").replace('"', '\\"').replace("$", "\\$").replace("`", "\\`")
        return f'"{escaped}"'

    @staticmethod
    def _absolute_root(value, label):
        if not isinstance(value, str) or not value.startswith("/") or any(char in value for char in ("\x00", "\r", "\n")):
            raise AppError(f"Configura una ruta absoluta válida para {label}.", 503)
        normalized = str(PurePosixPath(value))
        if normalized == "." or ".." in PurePosixPath(normalized).parts:
            raise AppError(f"Configura una ruta absoluta válida para {label}.", 503)
        return normalized.rstrip("/") or "/"

    def _config(self):
        try:
            config = json.loads(self.config_path.read_text(encoding="utf-8"))
        except FileNotFoundError as exc:
            raise AppError("Configura config/file_transfer.json antes de generar comandos SCP.", 503) from exc
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            raise AppError("La configuración SCP no es un JSON válido.", 503) from exc
        if not isinstance(config, dict) or config.get("protocol", "scp").casefold() != "scp":
            raise AppError("El procedimiento de transferencia configurado debe ser SCP.", 503)
        executable = config.get("executable", "scp")
        identity = os.environ.get("ANTIJIRA_SCP_IDENTITY_FILE", config.get("identity_file", ""))
        user = os.environ.get("ANTIJIRA_SCP_USER", config.get("destination_user", ""))
        host = os.environ.get("ANTIJIRA_SCP_HOST", config.get("destination_host", ""))
        if not isinstance(executable, str) or not re.fullmatch(r"[A-Za-z0-9._/\\:-]{1,260}", executable):
            raise AppError("El ejecutable SCP configurado no es válido.", 503)
        if not isinstance(identity, str) or not 1 <= len(identity) <= 260:
            raise AppError("Configura el archivo de identidad SCP.", 503)
        if not isinstance(user, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9._-]{0,63}", user):
            raise AppError("El usuario de destino SCP no es válido.", 503)
        if not isinstance(host, str) or not re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9.-]{0,251}[A-Za-z0-9])?", host):
            raise AppError("El servidor de destino SCP no es válido.", 503)
        return {"executable": executable, "identity": identity, "user": user, "host": host,
            "source_root": self._absolute_root(config.get("source_root"), "source_root"),
            "destination_root": self._absolute_root(config.get("destination_root"), "destination_root")}

    def build(self, paths):
        if not isinstance(paths, list) or not paths:
            raise AppError("La solicitud no contiene archivos para transferir.", 409)
        config = self._config()
        commands = []
        for raw_path in paths:
            relative = normalize_external_path(raw_path)
            if any(char in relative for char in ("\x00", "\r", "\n")):
                raise AppError("La solicitud contiene una ruta insegura.", 409)
            source = f'{config["source_root"]}/{relative}' if config["source_root"] != "/" else f"/{relative}"
            relative_dir = relative.rpartition("/")[0]
            destination_path = config["destination_root"]
            if relative_dir:
                destination_path = f'{destination_path.rstrip("/")}/{relative_dir}'
            destination = f'{config["user"]}@{config["host"]}:{destination_path}'
            commands.append(f'{config["executable"]} -i {self._quoted(config["identity"])} '
                f'{self._quoted(source)} {self._quoted(destination)}')
        return {"protocol": "scp", "commands": commands, "command": "\n".join(commands),
            "file_count": len(commands)}
