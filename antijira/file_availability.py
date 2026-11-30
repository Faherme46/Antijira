"""Reservas, solicitudes y ocupación exclusiva de rutas externas."""
import threading
import hashlib
import re
from datetime import datetime, timezone

from pymongo.errors import BulkWriteError, DuplicateKeyError

from .domain import AppError
from .file_catalog import normalize_external_path
from .file_transfer import ScpCommandBuilder
from .auth import actor_assignee


class FileAvailabilityService:
    def __init__(self, store, catalog, config_loader, transfer_builder=None, notifications=None):
        self.store, self.catalog, self.config_loader = store, catalog, config_loader
        self.transfer_builder = transfer_builder or ScpCommandBuilder()
        self.notifications = notifications
        self._lock = threading.RLock()

    @staticmethod
    def _now():
        return datetime.now(timezone.utc)

    @staticmethod
    def _utc(value):
        return value.replace(tzinfo=timezone.utc) if isinstance(value, datetime) and value.tzinfo is None else value

    def _task(self, task_id):
        if type(task_id) is not int:
            raise AppError("Referencia de tarea inválida.")
        task = self.store.get_task_by_id(task_id)
        if not task:
            raise AppError("La tarea no existe.", 404)
        return task

    def _require_task_access(self, task, actor, action="gestionar archivos"):
        if actor and actor.get("role") == "admin":
            return
        responsible = actor_assignee(actor, self.config_loader()["people"])
        if not responsible or task.get("assignee") != responsible:
            raise AppError(f"Solo puedes {action} en tareas que tienes asignadas.", 403)

    def _catalog_files(self, paths=None):
        wanted = {normalize_external_path(path) for path in paths} if paths is not None else None
        files = {item["path"]: item for item in self.catalog.items() if item["type"] == "file" and (wanted is None or item["path"] in wanted)}
        if wanted is not None and set(files) != wanted:
            raise AppError("Uno o más archivos no existen en el catálogo externo.", 409)
        return files

    @staticmethod
    def _require_admin(actor, message="Solo un administrador puede realizar esta operación."):
        if not actor or actor.get("role") != "admin":
            raise AppError(message, 403)

    def upload_rules(self, actor):
        self._require_admin(actor)
        rows = []
        for item in self.store.db.file_upload_rules.find().sort("path", 1):
            rows.append({"path": item["path"], "name": item["name"], "classification": "night",
                "created_by": item["created_by"], "created_at": item["created_at"].isoformat()})
        return rows

    def add_night_upload_path(self, path, actor):
        self._require_admin(actor, "Solo un administrador puede configurar rutas de subida nocturna.")
        normalized = normalize_external_path(path)
        file = self._catalog_files([normalized])[normalized]
        now = self._now()
        result = self.store.db.file_upload_rules.update_one({"_id": normalized}, {"$setOnInsert": {
            "_id": normalized, "path": normalized, "name": file["name"], "classification": "night",
            "created_by": actor["username"], "created_by_id": actor.get("id"), "created_at": now}}, upsert=True)
        if result.upserted_id is not None:
            self.store.record_audit("file.upload_rule_add", actor, {"path": normalized, "classification": "night"})
        return {"path": normalized, "name": file["name"], "classification": "night"}

    def remove_night_upload_path(self, path, actor):
        self._require_admin(actor, "Solo un administrador puede configurar rutas de subida nocturna.")
        normalized = normalize_external_path(path)
        result = self.store.db.file_upload_rules.delete_one({"_id": normalized})
        if not result.deleted_count:
            raise AppError("La ruta nocturna ya no existe.", 404)
        self.store.record_audit("file.upload_rule_remove", actor, {"path": normalized, "classification": "night"})
        return {"path": normalized, "classification": "day"}

    def upload_classification(self, paths):
        normalized = [normalize_external_path(path) for path in paths]
        return "night" if self.store.db.file_upload_rules.count_documents({"_id": {"$in": normalized}}) else "day"

    def catalog_tree(self, force=False):
        self.process_due_requests()
        claims = {item["_id"]: item for item in self.store.db.file_claims.find()}
        night_paths = {item["_id"] for item in self.store.db.file_upload_rules.find({}, {"_id": 1})}
        def decorate(nodes):
            result = []
            for node in nodes:
                item = {key: value for key, value in node.items() if key != "children"}
                claim = claims.get(item["path"])
                item["availability"] = "in_use" if claim and claim.get("state") == "in_use" else "pending" if claim else "available"
                item["upload_classification"] = "night" if item["path"] in night_paths else "day"
                if claim:
                    item["occupation"] = {"task_id": claim.get("task_id"), "task_code": claim.get("task_code"),
                        "assignee": claim.get("assignee"), "request_id": claim.get("request_id")}
                item["children"] = decorate(node.get("children", []))
                result.append(item)
            return result
        return {"tree": decorate(self.catalog.tree(force)), "count": len(self.catalog.items())}

    def associate(self, task_id, paths, actor):
        task = self._task(task_id)
        self._require_task_access(task, actor, "asociar archivos")
        if not isinstance(paths, list) or not 1 <= len(paths) <= 100:
            raise AppError("Selecciona entre 1 y 100 archivos.")
        files = self._catalog_files(paths)
        now = self._now()
        for path, item in files.items():
            self.store.db.task_file_associations.update_one(
                {"task_id": task["id"], "path": path},
                {"$setOnInsert": {"_id": self.store._next("task_file_association_id"), "task_id": task["id"],
                    "task_code": task.get("code"), "path": path, "name": item["name"],
                    "associated_by": actor["username"], "associated_by_id": actor.get("id"), "associated_at": now}}, upsert=True)
        self.store.record_audit("file.associate", actor, {"task_id": task["id"], "code": task.get("code"), "paths": sorted(files)})
        return self.associations(task["id"])

    def associations(self, task_id):
        task = self._task(task_id)
        rows = []
        claims = {item["_id"]: item for item in self.store.db.file_claims.find({"task_id": task["id"]})}
        for item in self.store.db.task_file_associations.find({"task_id": task["id"]}).sort("associated_at", -1):
            claim = claims.get(item["path"])
            rows.append({"id": item["_id"], "task_id": item["task_id"], "path": item["path"], "name": item["name"],
                "associated_by": item["associated_by"], "associated_at": item["associated_at"].isoformat(),
                "availability": claim.get("state") if claim else "available"})
        return {"task": task, "files": rows}

    def task_activity(self, task_id):
        """Resume solicitudes y usos de archivos de una sola tarea."""
        task = self._task(task_id)
        associated = self.associations(task["id"])["files"]
        availability_documents = list(self.store.db.file_requests.find(
            {"task_id": task["id"]}).sort("created_at", -1).limit(100))
        upload_documents = list(self.store.db.upload_requests.find(
            {"task_id": task["id"]}).sort("created_at", -1).limit(100))
        return {
            "task": task,
            "active_files": [item for item in associated if item.get("availability") == "in_use"],
            "availability_requests": [self._public_request(item) for item in availability_documents],
            "upload_requests": [self._public_upload_request(item) for item in upload_documents],
        }

    def active_uses(self, actor):
        query = {"state": "in_use"}
        if actor.get("role") != "admin":
            responsible = actor_assignee(actor, self.config_loader()["people"])
            if not responsible:
                return []
            query["assignee"] = responsible
        claims = list(self.store.db.file_claims.find(query).sort("occupied_at", -1))
        task_ids = sorted({item.get("task_id") for item in claims if type(item.get("task_id")) is int})
        tasks = {item["_id"]: self.store.public(item) for item in
            self.store.db.tasks.find({"_id": {"$in": task_ids}})} if task_ids else {}
        grouped = {}
        for claim in claims:
            task = tasks.get(claim.get("task_id"))
            if not task:
                continue
            group = grouped.setdefault(task["id"], {"task": task, "files": []})
            occupied = claim.get("occupied_at")
            group["files"].append({"path": claim["_id"], "name": claim.get("name"),
                "occupied_at": occupied.isoformat() if isinstance(occupied, datetime) else occupied})
        return sorted(grouped.values(), key=lambda item: (item["task"].get("code") or "").casefold())

    @staticmethod
    def _sql_attachment(value):
        if value in (None, ""):
            return None
        if not isinstance(value, dict):
            raise AppError("El adjunto SQL no es válido.")
        name, content = value.get("name", ""), value.get("content", "")
        if not isinstance(name, str) or not re.fullmatch(r"[^/\\]{1,180}\.sql", name.strip(), re.IGNORECASE):
            raise AppError("El adjunto debe ser un archivo .sql con un nombre válido.")
        if not isinstance(content, str) or "\x00" in content:
            raise AppError("El contenido del adjunto SQL no es texto válido.")
        encoded = content.encode("utf-8")
        if not encoded or len(encoded) > 512 * 1024:
            raise AppError("El adjunto SQL debe contener entre 1 byte y 512 KB.")
        return {"name": name.strip(), "content": content, "size": len(encoded),
            "sha256": hashlib.sha256(encoded).hexdigest()}

    def create_upload_request(self, task_id, paths, comments, sql_text, sql_attachment, actor):
        with self._lock:
            task = self._task(task_id)
            self._require_task_access(task, actor, "solicitar una subida")
            if str(task.get("status", "")).strip().casefold() != "por subir":
                raise AppError("La tarea debe estar en estado Por subir para solicitar una subida.", 409)
            if not isinstance(paths, list) or not 1 <= len(paths) <= 100:
                raise AppError("Selecciona entre 1 y 100 archivos asociados.")
            normalized = sorted({normalize_external_path(path) for path in paths})
            associations = {item["path"]: item for item in self.store.db.task_file_associations.find(
                {"task_id": task["id"], "path": {"$in": normalized}})}
            if set(associations) != set(normalized):
                raise AppError("Todos los archivos deben estar asociados a la tarea.", 409)
            claims = {item["_id"]: item for item in self.store.db.file_claims.find(
                {"_id": {"$in": normalized}, "task_id": task["id"], "state": "in_use"})}
            if set(claims) != set(normalized):
                raise AppError("Todos los archivos deben estar aprobados y en uso por esta tarea.", 409)
            if not isinstance(comments, str) or len(comments.strip()) > 15000:
                raise AppError("Los comentarios no pueden superar 15000 caracteres.")
            if not isinstance(sql_text, str) or len(sql_text) > 512 * 1024 or "\x00" in sql_text:
                raise AppError("El SQL escrito no es válido o supera 512 KB.")
            attachment = self._sql_attachment(sql_attachment)
            now = self._now()
            request_id = self.store._next("upload_request_id")
            classification = self.upload_classification(normalized)
            document = {"_id": request_id, "task_id": task["id"], "task_code": task.get("code"), "task_name": task.get("name"),
                "requester_id": actor.get("id"), "requester": actor["username"], "responsible": task.get("assignee"),
                "files": [{"path": path, "name": associations[path]["name"]} for path in normalized],
                "classification": classification, "status": "pending", "comments": comments.strip(),
                "sql_text": sql_text, "sql_attachment": attachment, "created_at": now,
                "history": [{"event": "created", "actor": actor["username"], "at": now,
                    "classification": classification, "paths": normalized}]}
            try:
                self.store.db.upload_requests.insert_one(document)
            except DuplicateKeyError as exc:
                raise AppError("La tarea ya tiene una solicitud de subida pendiente.", 409) from exc
            self.store.record_audit("upload.request_create", actor, {"upload_request_id": request_id,
                "task_id": task["id"], "code": task.get("code"), "classification": classification, "paths": normalized,
                "has_sql_text": bool(sql_text), "sql_attachment": attachment["name"] if attachment else None})
            if self.notifications:
                label = "nocturna" if classification == "night" else "diurna"
                self.notifications.create(self.notifications.active_admins(), "upload_requested",
                    f"Solicitud de subida {label}",
                    f'{task.get("code")} · {task.get("assignee")} · {len(normalized)} archivo(s)',
                    "upload_request", request_id, task.get("code"), "pending", "Pendiente de confirmación")
            return self._public_upload_request(document, details=True)

    @staticmethod
    def _public_upload_request(item, details=False):
        result = {"id": item["_id"], "task_id": item["task_id"], "task_code": item.get("task_code"), "task_name": item.get("task_name", ""),
            "requester": item.get("requester"), "responsible": item.get("responsible"), "files": item.get("files", []),
            "classification": item.get("classification", "day"), "status": item.get("status", "pending"),
            "comments": item.get("comments", ""), "created_at": item["created_at"].isoformat(),
            "sql_attachment": {key: value for key, value in (item.get("sql_attachment") or {}).items() if key != "content"} or None,
            "has_sql_text": bool(item.get("sql_text")), "confirmed_by": item.get("confirmed_by"),
            "confirmed_at": item["confirmed_at"].isoformat() if isinstance(item.get("confirmed_at"), datetime) else item.get("confirmed_at")}
        if details:
            result["sql_text"] = item.get("sql_text", "")
            if item.get("sql_attachment"):
                result["sql_attachment"] = dict(item["sql_attachment"])
            result["history"] = [{**event, "at": event["at"].isoformat() if isinstance(event.get("at"), datetime) else event.get("at")} for event in item.get("history", [])]
        return result

    def list_upload_requests(self, view=None):
        query = {}
        if view == "pending":
            query["status"] = "pending"
        elif view == "history":
            query["status"] = {"$ne": "pending"}
        documents = list(self.store.db.upload_requests.find(query).sort("created_at", -1).limit(200))
        self._add_task_names(documents)
        return [self._public_upload_request(item) for item in documents]

    def get_upload_request(self, request_id):
        item = self.store.db.upload_requests.find_one({"_id": request_id})
        if not item:
            raise AppError("La solicitud de subida no existe.", 404)
        return self._public_upload_request(item, details=True)

    def generate_transfer_command(self, request_id, actor):
        item = self.store.db.upload_requests.find_one({"_id": request_id})
        if not item:
            raise AppError("La solicitud de subida no existe.", 404)
        result = self.transfer_builder.build([file["path"] for file in item.get("files", [])])
        generated_at = self._now()
        self.store.record_audit("upload.transfer_command_generate", actor, {
            "upload_request_id": request_id, "task_id": item.get("task_id"),
            "code": item.get("task_code"), "protocol": result["protocol"],
            "file_count": result["file_count"]})
        return {**result, "request_id": request_id, "task_code": item.get("task_code"),
            "generated_at": generated_at.isoformat()}

    def confirm_upload_request(self, request_id, actor):
        self._require_admin(actor, "Solo un administrador puede confirmar una subida.")
        task_service = getattr(self, "task_service", None)
        if task_service is None:
            raise AppError("El servicio de tareas no está disponible para confirmar la subida.", 503)
        with self._lock:
            request = self.store.db.upload_requests.find_one({"_id": request_id, "status": "pending"})
            if not request:
                raise AppError("La solicitud ya no está pendiente.", 409)
            task = self._task(request["task_id"])
            if str(task.get("status", "")).strip().casefold() != "por subir":
                raise AppError("La tarea debe permanecer en estado Por subir para confirmar la solicitud.", 409)
            if "SUBIDA" not in self.config_loader()["statuses"]:
                raise AppError("El estado SUBIDA no está configurado.", 503)
            updated_task = task_service.update_task(task["category"], task["id"],
                {"revision": task["revision"], "status": "SUBIDA"}, actor,
                transition_source="upload_confirmation")
            now = self._now()
            event = {"event": "confirmed_uploaded", "actor": actor["username"], "at": now,
                "previous_task_status": task.get("status"), "new_task_status": "SUBIDA"}
            result = self.store.db.upload_requests.update_one({"_id": request_id, "status": "pending"}, {
                "$set": {"status": "uploaded", "confirmed_by": actor["username"],
                    "confirmed_by_id": actor.get("id"), "confirmed_at": now},
                "$push": {"history": event}})
            if result.matched_count != 1:
                raise AppError("La solicitud cambió durante la confirmación. Revisa su estado.", 409)
            details = {"upload_request_id": request_id, "task_id": task["id"], "code": task.get("code"),
                "previous_status": task.get("status"), "new_status": "SUBIDA"}
            self.store.record_audit("upload.request_confirm", actor, details)
            self.store.record_audit("upload.task_status_changed", actor, details)
            if self.notifications:
                self.notifications.update_target("upload_request", request_id, "uploaded", "Subida confirmada")
                self.notifications.mark_target_read(actor.get("id"), "upload_request", request_id)
            confirmed = self.store.db.upload_requests.find_one({"_id": request_id})
            response = self._public_upload_request(confirmed, details=True)
            response["task"] = updated_task
            return response

    def _participants(self, actor):
        return [{"id": item["_id"], "username": item["username"]} for item in self.store.db.users.find(
            {"active": True, "_id": {"$ne": actor.get("id")}}, {"username": 1}).sort("username_key", 1)]

    def create_request(self, task_id, paths, actor):
        with self._lock:
            task = self._task(task_id)
            self._require_task_access(task, actor, "solicitar disponibilidad")
            if task.get("status") in set(self.config_loader()["completed_statuses"]):
                raise AppError("No se puede solicitar disponibilidad para una tarea terminada.", 409)
            files = self._catalog_files(paths)
            self.associate(task_id, list(files), actor)
            now, request_id = self._now(), self.store._next("file_request_id")
            participants = self._participants(actor)
            request = {"_id": request_id, "task_id": task["id"], "task_code": task.get("code"), "task_name": task.get("name"),
                "requester_id": actor.get("id"), "requester": actor["username"], "responsible": task.get("assignee"),
                "files": [{"path": path, "name": item["name"]} for path, item in sorted(files.items())],
                "required_users": participants, "responses": [], "status": "pending", "created_at": now,
                "history": [{"event": "created", "actor": actor["username"], "at": now}]}
            self.store.db.file_requests.insert_one(request)
            claims = [{"_id": path, "name": item["name"], "state": "pending", "request_id": request_id,
                "task_id": task["id"], "task_code": task.get("code"), "assignee": task.get("assignee"),
                "responsible_user_id": actor.get("id"), "created_at": now} for path, item in files.items()]
            try:
                if claims:
                    self.store.db.file_claims.insert_many(claims, ordered=True)
            except (DuplicateKeyError, BulkWriteError) as exc:
                self.store.db.file_claims.delete_many({"request_id": request_id})
                self.store.db.file_requests.delete_one({"_id": request_id})
                raise AppError("Uno de los archivos ya está pendiente o en uso por otra tarea.", 409) from exc
            self.store.record_audit("file.request_create", actor, {"request_id": request_id, "task_id": task["id"], "paths": sorted(files)})
            if self.notifications and participants:
                self.notifications.create(participants, "file_availability_requested", "Solicitud de disponibilidad",
                    f'{actor["username"]} solicita {len(files)} archivo(s) para {task.get("code")}.',
                    "file_request", request_id, task.get("code"), "pending", f"0/{len(participants)} respuestas")
            if not participants:
                self._approve(request_id, actor, automatic=False, reason="No hay otros desarrolladores requeridos.")
            return self.get_request(request_id)

    def get_request(self, request_id):
        item = self.store.db.file_requests.find_one({"_id": request_id})
        if not item:
            raise AppError("La solicitud no existe.", 404)
        return self._public_request(item)

    @staticmethod
    def _public_request(item):
        result = {key: value for key, value in item.items() if key != "_id"}
        result["id"] = item["_id"]
        for key in ("created_at", "decided_at"):
            if isinstance(result.get(key), datetime): result[key] = result[key].isoformat()
        for response in result.get("responses", []):
            if isinstance(response.get("at"), datetime): response["at"] = response["at"].isoformat()
        for event in result.get("history", []):
            if isinstance(event.get("at"), datetime): event["at"] = event["at"].isoformat()
        for key in ("created_at", "approved_at"):
            if isinstance(result.get("auto_approval", {}).get(key), datetime):
                result["auto_approval"][key] = result["auto_approval"][key].isoformat()
        return result

    def list_requests(self, actor):
        self.process_due_requests()
        documents = list(self.store.db.file_requests.find().sort("created_at", -1).limit(100))
        self._add_task_names(documents)
        rows = [self._public_request(item) for item in documents]
        notifications = sum(row["status"] == "pending" and any(user["id"] == actor.get("id") for user in row["required_users"])
            and not any(response["user_id"] == actor.get("id") for response in row["responses"]) for row in rows)
        return {"requests": rows, "notifications": notifications}

    def _add_task_names(self, documents):
        """Completa solicitudes antiguas con una única consulta agrupada de tareas."""
        missing = {item.get("task_id") for item in documents if not item.get("task_name")}
        missing.discard(None)
        if not missing:
            return
        names = {item["_id"]: item.get("name", "") for item in
            self.store.db.tasks.find({"_id": {"$in": list(missing)}}, {"name": 1})}
        for item in documents:
            if not item.get("task_name"):
                item["task_name"] = names.get(item.get("task_id"), "")

    def respond(self, request_id, decision, reason, actor):
        if decision not in ("approved", "rejected"):
            raise AppError("La respuesta debe ser aprobar o rechazar.")
        if decision == "rejected" and (not isinstance(reason, str) or not reason.strip()):
            raise AppError("Indica el conflicto o motivo del rechazo.")
        with self._lock:
            request = self.store.db.file_requests.find_one({"_id": request_id, "status": "pending"})
            if not request:
                raise AppError("La solicitud ya no está pendiente.", 409)
            required = {item["id"]: item for item in request["required_users"]}
            if actor.get("id") not in required:
                raise AppError("No estás habilitado para responder esta solicitud.", 403)
            if any(item["user_id"] == actor.get("id") for item in request.get("responses", [])):
                raise AppError("Ya respondiste esta solicitud.", 409)
            now = self._now()
            response = {"user_id": actor["id"], "username": actor["username"], "decision": decision,
                "reason": reason.strip() if isinstance(reason, str) else "", "at": now,
                "elapsed_seconds": int((now - self._utc(request["created_at"])).total_seconds())}
            self.store.db.file_requests.update_one({"_id": request_id, "status": "pending"},
                {"$push": {"responses": response, "history": {"event": "response", "actor": actor["username"], "at": now, "decision": decision, "reason": response["reason"]}}})
            self.store.record_audit("file.request_response", actor, {"request_id": request_id, "decision": decision, "reason": response["reason"]})
            if self.notifications:
                self.notifications.mark_target_read(actor.get("id"), "file_request", request_id)
                self.notifications.update_target("file_request", request_id, "pending",
                    f'{len(request.get("responses", [])) + 1}/{len(request["required_users"])} respuestas')
            if decision == "rejected":
                self._reject(request_id, actor, response["reason"])
            else:
                self._maybe_finalize(request_id)
            return self.get_request(request_id)

    def _reject(self, request_id, actor, reason):
        request = self.store.db.file_requests.find_one({"_id": request_id, "status": "pending"})
        now = self._now()
        self.store.db.file_requests.update_one({"_id": request_id, "status": "pending"},
            {"$set": {"status": "rejected", "decided_at": now}, "$push": {"history": {"event": "rejected", "actor": actor["username"], "at": now, "reason": reason}}})
        self.store.db.file_claims.delete_many({"request_id": request_id, "state": "pending"})
        self.store.record_audit("file.request_rejected", actor, {"request_id": request_id, "reason": reason})
        if self.notifications and request:
            self.notifications.update_target("file_request", request_id, "rejected", "Solicitud rechazada")
            self.notifications.create([{"id": request.get("requester_id"), "username": request.get("requester")}],
                "file_availability_rejected", "Disponibilidad rechazada",
                f'{request.get("task_code")} · {actor["username"]}: {reason}', "file_request", request_id,
                request.get("task_code"), "rejected", "Solicitud rechazada")

    def _approve(self, request_id, actor=None, automatic=False, reason=""):
        request = self.store.db.file_requests.find_one({"_id": request_id, "status": "pending"})
        if not request: return False
        paths = [item["path"] for item in request["files"]]
        claims = list(self.store.db.file_claims.find({"_id": {"$in": paths}, "request_id": request_id, "state": "pending"}))
        if len(claims) != len(paths): return False
        now = self._now()
        self.store.db.file_claims.update_many({"request_id": request_id, "state": "pending"},
            {"$set": {"state": "in_use", "occupied_at": now}})
        event = {"event": "auto_approved_exception" if automatic else "approved", "actor": actor["username"] if actor else "system", "at": now, "reason": reason}
        self.store.db.file_requests.update_one({"_id": request_id, "status": "pending"},
            {"$set": {"status": "approved", "decided_at": now, "approval_mode": "exception" if automatic else "explicit"}, "$push": {"history": event}})
        self.store.record_audit("file.request_auto_approved" if automatic else "file.request_approved", actor, {"request_id": request_id, "reason": reason})
        if self.notifications:
            detail = "Aprobada por excepción" if automatic else "Solicitud aprobada"
            self.notifications.update_target("file_request", request_id, "approved", detail)
            self.notifications.create([{"id": request.get("requester_id"), "username": request.get("requester")}],
                "file_availability_approved", "Disponibilidad aprobada",
                f'{request.get("task_code")} · {len(paths)} archivo(s) disponibles.', "file_request", request_id,
                request.get("task_code"), "approved", detail)
        return True

    def _maybe_finalize(self, request_id, now=None):
        request = self.store.db.file_requests.find_one({"_id": request_id, "status": "pending"})
        if not request: return
        responses = {item["user_id"]: item for item in request.get("responses", [])}
        if any(item["decision"] == "rejected" for item in responses.values()): return
        pending = [item for item in request["required_users"] if item["id"] not in responses]
        if not pending:
            self._approve(request_id, reason="Todos los desarrolladores requeridos aprobaron.")
            return
        now = now or self._now()
        elapsed = int((now - self._utc(request["created_at"])).total_seconds())
        if elapsed < 600 or len(pending) != 1 or len(responses) != len(request["required_users"]) - 1: return
        absent = pending[0]
        paths = [item["path"] for item in request["files"]]
        if self.store.db.file_claims.count_documents({"_id": {"$in": paths}, "state": "in_use", "responsible_user_id": absent["id"]}): return
        reason = "Pasaron al menos diez minutos; solo faltó una respuesta, no hubo rechazos y el usuario ausente no ocupaba los archivos."
        if self._approve(request_id, automatic=True, reason=reason):
            approved_at = self._now()
            detail = {"absent_user_id": absent["id"], "absent_username": absent["username"],
                "request_id": request_id, "created_at": request["created_at"], "approved_at": approved_at,
                "elapsed_seconds": elapsed, "reason": reason}
            self.store.db.file_requests.update_one({"_id": request_id}, {"$set": {"auto_approval": detail}})
            self.store.record_audit("file.request_auto_approval_exception", None, {
                "request_id": request_id, "absent_user_id": absent["id"], "absent_username": absent["username"],
                "created_at": self._utc(request["created_at"]).isoformat(), "approved_at": approved_at.isoformat(),
                "elapsed_seconds": elapsed, "reason": reason})

    def process_due_requests(self):
        threshold = self._now().timestamp() - 600
        for request in self.store.db.file_requests.find({"status": "pending"}):
            if request["created_at"].timestamp() <= threshold:
                self._maybe_finalize(request["_id"])

    def release_task_files(self, task, actor=None):
        with self._lock:
            claims = list(self.store.db.file_claims.find({"task_id": task["id"]}))
            if not claims: return 0
            paths = [item["_id"] for item in claims]
            self.store.db.file_claims.delete_many({"task_id": task["id"]})
            now = self._now()
            self.store.db.file_requests.update_many({"task_id": task["id"], "status": "pending"},
                {"$set": {"status": "cancelled", "decided_at": now}, "$push": {"history": {"event": "cancelled_on_task_completion", "actor": actor["username"] if actor else "system", "at": now}}})
            self.store.db.file_requests.update_many({"task_id": task["id"], "status": "approved"},
                {"$push": {"history": {"event": "released_on_task_completion", "actor": actor["username"] if actor else "system", "at": now, "paths": paths}}})
            if self.notifications:
                for request in self.store.db.file_requests.find({"task_id": task["id"]}, {"_id": 1, "status": 1}):
                    if request.get("status") == "cancelled":
                        self.notifications.update_target("file_request", request["_id"], "cancelled", "Solicitud cancelada")
            self.store.record_audit("file.release_on_completion", actor, {"task_id": task["id"], "code": task.get("code"), "paths": paths})
            return len(paths)

    def statistics(self):
        rows = {item["_id"]: {"user_id": item["_id"], "username": item["username"], "received": 0,
            "approved": 0, "rejected": 0, "unanswered": 0, "auto_absent": 0, "average_response_seconds": 0,
            "_times": []} for item in self.store.db.users.find({}, {"username": 1})}
        for request in self.store.db.file_requests.find():
            responses = {item["user_id"]: item for item in request.get("responses", [])}
            for user in request.get("required_users", []):
                row = rows.setdefault(user["id"], {"user_id": user["id"], "username": user["username"], "received": 0, "approved": 0, "rejected": 0, "unanswered": 0, "auto_absent": 0, "average_response_seconds": 0, "_times": []})
                row["received"] += 1
                response = responses.get(user["id"])
                if response:
                    row["approved" if response["decision"] == "approved" else "rejected"] += 1
                    row["_times"].append(response.get("elapsed_seconds", 0))
                elif request.get("status") == "pending" or request.get("auto_approval", {}).get("absent_user_id") == user["id"]:
                    row["unanswered"] += 1
            absent_id = request.get("auto_approval", {}).get("absent_user_id")
            if absent_id in rows: rows[absent_id]["auto_absent"] += 1
        result = []
        for row in rows.values():
            times = row.pop("_times")
            row["average_response_seconds"] = round(sum(times) / len(times)) if times else 0
            result.append(row)
        return sorted(result, key=lambda item: item["username"].casefold())
