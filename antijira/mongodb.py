"""Repositorio MongoDB: consecutivos atómicos y edición con control de versión."""
import os
import re
import threading
from datetime import datetime, timezone
from functools import wraps
from uuid import uuid4

from bson.decimal128 import Decimal128
from pymongo import MongoClient, ReturnDocument
from pymongo.errors import DuplicateKeyError, PyMongoError

from .domain import AppError, ROOT, numeric_priority, read_json, parameters


def database_operation(function):
    @wraps(function)
    def wrapped(*args, **kwargs):
        try:
            return function(*args, **kwargs)
        except DuplicateKeyError as exc:
            raise AppError("El código o registro ya existe en MongoDB. Actualiza antes de reintentar.", 409) from exc
        except PyMongoError as exc:
            # No devolver detalles del driver que puedan contener URI o credenciales.
            raise AppError("No se pudo completar la operación en MongoDB. Comprueba el servicio y la configuración. Si estabas guardando, actualiza antes de reintentar.", 503) from exc
    return wrapped


class MongoStore:
    def __init__(self, database=None, config_path=None, categories_path=None):
        self.config_path = config_path or ROOT / "config"/  "mongodb.json"
        self.categories_path = categories_path or ROOT / "config"/ "categories.json"
        self._database = database
        self.client = None
        self._ready = False
        self._init_lock = threading.Lock()

    def categories(self):
        categories = read_json(self.categories_path).get("categories")
        if not isinstance(categories, list) or not categories:
            raise AppError("Configura las categorías en config/categories.json.", 503)
        for item in categories:
            if not isinstance(item, dict) or any(not isinstance(item.get(k), str) or not item[k].strip() for k in ("id", "name", "code_prefix")):
                raise AppError("Cada categoría necesita id, name y code_prefix.", 503)
            if not re.fullmatch(r"[a-z0-9_-]+", item["id"]) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,15}", item["code_prefix"]):
                raise AppError("Identificador o prefijo de categoría inválido.", 503)
            if type(item.get("code_digits")) is not int or not 1 <= item["code_digits"] <= 10:
                raise AppError("code_digits debe estar entre 1 y 10.", 503)
        for key in ("id", "code_prefix"):
            if len({item[key] for item in categories}) != len(categories):
                raise AppError(f"Las categorías deben tener {key} únicos.", 503)
        return categories

    def category(self, category_id):
        for item in self.categories():
            if item["id"] == category_id:
                return item
        raise AppError("La categoría seleccionada no existe.", 404)

    @property
    def db(self):
        if self._database is None:
            from pathlib import Path
            if not Path(self.config_path).exists() and not os.environ.get("ANTIJIRA_MONGODB_URI"):
                raise AppError("Falta la conexión MongoDB. Crea config/mongodb.json desde el ejemplo y configura la URI de Atlas, o define ANTIJIRA_MONGODB_URI.", 503)
            config = read_json(self.config_path) if Path(self.config_path).exists() else read_json(ROOT / "config" / "mongodb.example.json")
            uri = os.environ.get("ANTIJIRA_MONGODB_URI", config.get("uri", ""))
            name = os.environ.get("ANTIJIRA_MONGODB_DATABASE", config.get("database", "antijira"))
            timeout = config.get("timeout_ms", 5000)
            if not isinstance(uri, str) or not uri.startswith(("mongodb://", "mongodb+srv://")):
                raise AppError("Configura una URI MongoDB válida en el archivo privado o en ANTIJIRA_MONGODB_URI.", 503)
            if not isinstance(name, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,63}", name) or type(timeout) is not int or not 100 <= timeout <= 60000:
                raise AppError("Nombre de base de datos o timeout de MongoDB inválido.", 503)
            self.client = MongoClient(uri, serverSelectionTimeoutMS=timeout, connectTimeoutMS=timeout, socketTimeoutMS=timeout, appname="Antijira", tz_aware=True)
            self._database = self.client[name]
        return self._database

    @database_operation
    def initialize(self):
        with self._init_lock:
            if self._ready:
                return
            db = self.db
            db.command("ping")
            db.tasks.create_index("code", unique=True, name="unique_task_code")
            db.tasks.create_index("migration_key", unique=True, partialFilterExpression={"migration_key": {"$type": "string"}}, name="unique_migration_source")
            db.tasks.create_index([("category", 1), ("status", 1), ("priority", 1)])
            db.tasks.create_index("assignee")
            db.tasks.create_index("project_id")
            db.tasks.create_index("origin_development_id")
            db.projects.create_index("code", unique=True, name="unique_project_code")
            db.projects.create_index([("assignee", 1), ("updated_at", -1)])
            db.users.create_index("username_key", unique=True, name="unique_username")
            db.sessions.create_index("expires_at", expireAfterSeconds=0, name="expire_sessions")
            db.audit.create_index([("created_at", -1)])
            db.file_requests.create_index([("status", 1), ("created_at", 1)])
            db.file_requests.create_index("task_id")
            db.task_file_associations.create_index([("task_id", 1), ("path", 1)], unique=True, name="unique_task_file_path")
            db.upload_requests.create_index([("status", 1), ("created_at", -1)])
            db.upload_requests.create_index("task_id", unique=True, partialFilterExpression={"status": "pending"}, name="one_active_upload_per_task")
            db.notifications.create_index([("user_id", 1), ("created_at", -1)])
            db.notifications.create_index([("user_id", 1), ("read_at", 1)])
            db.notifications.create_index([("target_type", 1), ("target_id", 1)])
            # Recupera el máximo real si se restauraron documentos sin contadores.
            maximum = db.tasks.find_one(sort=[("_id", -1)], projection={"_id": 1})
            db.counters.update_one({"_id": "task_id"}, {"$max": {"value": maximum["_id"] if maximum else 1}}, upsert=True)
            maximum_project = db.projects.find_one(sort=[("_id", -1)], projection={"_id": 1})
            db.counters.update_one({"_id": "project_id"}, {"$max": {"value": maximum_project["_id"] if maximum_project else 0}}, upsert=True)
            maximum_notification = db.notifications.find_one(sort=[("_id", -1)], projection={"_id": 1})
            db.counters.update_one({"_id": "notification_id"}, {"$max": {"value": maximum_notification["_id"] if maximum_notification else 0}}, upsert=True)
            project_config = parameters()
            project_pattern = re.compile(re.escape(project_config["project_code_prefix"]) + r"(\d+)$")
            maximum_project_code = 0
            for project in db.projects.find({}, {"code": 1}):
                match = project_pattern.fullmatch(project.get("code", ""))
                if match:
                    maximum_project_code = max(maximum_project_code, int(match[1]))
            db.counters.update_one({"_id": "project_code"}, {"$max": {"value": maximum_project_code}}, upsert=True)
            for category in self.categories():
                maximum = 0
                pattern = re.compile(re.escape(category["code_prefix"]) + r"(\d+)$")
                for task in db.tasks.find({"category": category["id"]}, {"code": 1}):
                    match = pattern.fullmatch(task.get("code", ""))
                    if match:
                        maximum = max(maximum, int(match[1]))
                db.counters.update_one({"_id": "code:" + category["id"]}, {"$max": {"value": maximum}}, upsert=True)
            self._ready = True

    def _next(self, counter):
        value = self.db.counters.find_one_and_update({"_id": counter}, {"$inc": {"value": 1}}, upsert=True, return_document=ReturnDocument.AFTER)
        return value["value"]

    def _code(self, category):
        return f"{category['code_prefix']}{self._next('code:' + category['id']):0{category['code_digits']}d}"

    def _project_code(self):
        config = parameters()
        return f"{config['project_code_prefix']}{self._next('project_code'):0{config['project_code_digits']}d}"

    @staticmethod
    def encode(task):
        data = dict(task)
        try:
            data["priority"] = Decimal128(numeric_priority(data.get("priority", "")))
        except AppError:
            # Datos históricos inválidos permanecen visibles y corregibles.
            data["priority"] = str(data.get("priority", ""))
        return data

    @staticmethod
    def public(document):
        if document is None:
            return None
        data = {k: v for k, v in document.items() if not k.startswith("_") and k not in ("migration_key", "legacy", "history")}
        data["id"] = document["_id"]
        data["row"] = document["_id"]  # Compatibilidad con el cliente: ahora es ID estable, no fila.
        if isinstance(data.get("priority"), Decimal128):
            data["priority"] = str(data["priority"].to_decimal())
        for key in ("created_at", "updated_at"):
            if isinstance(data.get(key), datetime):
                data[key] = data[key].isoformat()
        return data

    @database_operation
    def list_tasks(self):
        self.initialize()
        names = {item["id"]: item["name"] for item in self.categories()}
        tasks = []
        for document in self.db.tasks.find():
            task = self.public(document)
            task["category_name"] = names.get(task["category"], task.get("category_name", task["category"]))
            tasks.append(task)
        return tasks

    @database_operation
    def get(self, category_id, task_id):
        self.initialize()
        return self.public(self.db.tasks.find_one({"_id": task_id, "category": category_id}))

    @database_operation
    def get_task_by_id(self, task_id):
        self.initialize()
        return self.public(self.db.tasks.find_one({"_id": task_id}))

    @database_operation
    def search_developments(self, query, project_id=None):
        self.initialize()
        pattern = re.compile(re.escape(query.strip()), re.IGNORECASE)
        filters = {"category": "desarrollo", "$or": [{"code": pattern}, {"name": pattern}]}
        if project_id is not None:
            filters["project_id"] = project_id
        return [self.public(document) for document in self.db.tasks.find(filters).sort("updated_at", -1).limit(20)]

    @database_operation
    def search_tasks(self, query, assignee=None):
        self.initialize()
        pattern = re.compile(re.escape(query.strip()), re.IGNORECASE)
        filters = {"$or": [{"code": pattern}, {"name": pattern}]}
        if assignee is not None:
            filters["assignee"] = assignee
        return [self.public(document) for document in self.db.tasks.find(
            filters
        ).sort("updated_at", -1).limit(20)]

    @database_operation
    def related_errors(self, development_id):
        self.initialize()
        return [self.public(document) for document in self.db.tasks.find(
            {"category": "error", "origin_development_id": development_id}
        ).sort([("status", 1), ("priority", -1)])]

    @database_operation
    def count_related_errors(self, development_id):
        self.initialize()
        return self.db.tasks.count_documents({"category": "error", "origin_development_id": development_id})

    @database_operation
    def quality_statistics(self, completed_statuses):
        self.initialize()
        developments = list(self.db.tasks.find(
            {"category": "desarrollo"}, {"_id": 1, "code": 1, "name": 1, "assignee": 1, "project_id": 1}
        ))
        errors = list(self.db.tasks.find(
            {"category": "error"}, {"_id": 1, "origin_development_id": 1, "assignee": 1, "status": 1}
        ))
        development_by_id = {item["_id"]: item for item in developments}
        valid_errors = [item for item in errors if item.get("origin_development_id") in development_by_id]
        completed = set(completed_statuses)

        owner_rows = {}
        for development in developments:
            owner = development.get("assignee") or "Sin responsable"
            row = owner_rows.setdefault(owner, {"assignee": owner, "developments": 0,
                "linked_errors": 0, "developments_with_errors": 0, "error_rate": 0, "project_ids": set()})
            row["developments"] += 1
            if development.get("project_id") is not None:
                row["project_ids"].add(development["project_id"])
        errors_by_development = {}
        for error in valid_errors:
            errors_by_development.setdefault(error["origin_development_id"], []).append(error)
        for development_id, linked in errors_by_development.items():
            owner = development_by_id[development_id].get("assignee") or "Sin responsable"
            owner_rows[owner]["linked_errors"] += len(linked)
            owner_rows[owner]["developments_with_errors"] += 1
        for row in owner_rows.values():
            row["error_rate"] = round(row["linked_errors"] / row["developments"] * 100, 1) if row["developments"] else 0
            row["projects"] = len(row.pop("project_ids"))

        correction_rows = {}
        for error in errors:
            owner = error.get("assignee") or "Sin responsable"
            row = correction_rows.setdefault(owner, {"assignee": owner, "errors": 0, "linked_errors": 0,
                "unknown_origin": 0, "pending": 0, "completed": 0})
            row["errors"] += 1
            if error.get("origin_development_id") in development_by_id:
                row["linked_errors"] += 1
            else:
                row["unknown_origin"] += 1
            row["completed" if error.get("status") in completed else "pending"] += 1

        development_rows = []
        for development in developments:
            linked = errors_by_development.get(development["_id"], [])
            development_rows.append({"id": development["_id"], "code": development.get("code", ""),
                "name": development.get("name", ""), "assignee": development.get("assignee", ""),
                "error_count": len(linked),
                "pending_errors": sum(item.get("status") not in completed for item in linked),
                "completed_errors": sum(item.get("status") in completed for item in linked),
                "correction_assignees": sorted({item.get("assignee") or "Sin responsable" for item in linked})})
        development_rows.sort(key=lambda item: (-item["error_count"], item["code"]))
        projects = list(self.db.projects.find({}, {"code": 1, "name": 1, "assignee": 1}))
        developments_by_project = {}
        for development in developments:
            if development.get("project_id") is not None:
                developments_by_project.setdefault(development["project_id"], []).append(development)
        project_rows = []
        for project in projects:
            project_developments = developments_by_project.get(project["_id"], [])
            linked = [error for development in project_developments
                for error in errors_by_development.get(development["_id"], [])]
            project_rows.append({"id": project["_id"], "code": project.get("code", ""),
                "name": project.get("name", ""), "assignee": project.get("assignee", ""),
                "development_count": len(project_developments), "error_count": len(linked),
                "pending_errors": sum(item.get("status") not in completed for item in linked),
                "completed_errors": sum(item.get("status") in completed for item in linked),
                "correction_assignees": sorted({item.get("assignee") or "Sin responsable" for item in linked})})
        project_rows.sort(key=lambda item: (-item["error_count"], item["code"]))
        return {
            "summary": {"developments": len(developments), "errors": len(errors),
                "linked_errors": len(valid_errors), "unknown_origin": len(errors) - len(valid_errors),
                "developments_with_errors": len(errors_by_development),
                "error_rate": round(len(valid_errors) / len(developments) * 100, 1) if developments else 0},
            "development_owners": sorted(owner_rows.values(), key=lambda item: item["assignee"]),
            "correction_owners": sorted(correction_rows.values(), key=lambda item: item["assignee"]),
            "developments": development_rows,
            "projects": project_rows,
        }

    @staticmethod
    def public_project(document):
        if document is None:
            return None
        data = {key: value for key, value in document.items() if not key.startswith("_") and key != "history"}
        data["id"] = document["_id"]
        for key in ("created_at", "updated_at"):
            if isinstance(data.get(key), datetime):
                data[key] = data[key].isoformat()
        return data

    @database_operation
    def list_projects(self):
        self.initialize()
        return [self.public_project(document) for document in self.db.projects.find().sort("updated_at", -1)]

    @database_operation
    def get_project(self, project_id):
        self.initialize()
        return self.public_project(self.db.projects.find_one({"_id": project_id}))

    @database_operation
    def create_project(self, project, actor=None):
        self.initialize()
        now = datetime.now(timezone.utc)
        username = actor.get("username") if actor else "system"
        document = {**project, "_id": self._next("project_id"), "code": self._project_code(),
                    "revision": uuid4().hex, "created_by": username, "created_at": now, "updated_at": now,
                    "history": [{"action": "project.create", "actor": username, "at": now}]}
        self.db.projects.insert_one(document)
        self.record_audit("project.create", actor, {"project_id": document["_id"], "code": document["code"]})
        return self.public_project(document)

    @database_operation
    def update_project(self, old, changes, actor=None):
        self.initialize()
        now = datetime.now(timezone.utc)
        username = actor.get("username") if actor else "system"
        revision = uuid4().hex
        history_changes = {key: {"from": old.get(key), "to": value} for key, value in changes.items() if old.get(key) != value}
        document = self.db.projects.find_one_and_update(
            {"_id": old["id"], "revision": old["revision"]},
            {"$set": {**changes, "revision": revision, "updated_at": now},
             "$push": {"history": {"action": "project.update", "actor": username, "at": now, "changes": history_changes}}},
            return_document=ReturnDocument.AFTER)
        if document is None:
            raise AppError("El proyecto cambió desde que lo abriste. Actualiza y vuelve a intentarlo.", 409)
        self.record_audit("project.update", actor, {"project_id": old["id"], "code": old.get("code"), "changes": history_changes})
        return self.public_project(document)

    @database_operation
    def project_tasks(self, project_id):
        self.initialize()
        return [self.public(document) for document in self.db.tasks.find({"project_id": project_id})]

    @database_operation
    def project_candidates(self, assignee, query=""):
        self.initialize()
        filters = {"assignee": assignee, "$or": [{"project_id": {"$exists": False}}, {"project_id": None}]}
        if query.strip():
            pattern = re.compile(re.escape(query.strip()), re.IGNORECASE)
            filters = {"assignee": assignee, "$and": [
                {"$or": [{"project_id": {"$exists": False}}, {"project_id": None}]},
                {"$or": [
                    {"code": pattern}, {"name": pattern}, {"module": pattern},
                    {"description": pattern}, {"requirements": pattern}
                ]}
            ]}
        return [self.public(document) for document in self.db.tasks.find(filters).sort("priority", -1).limit(20)]

    @database_operation
    def search_projects(self, query, assignee=None):
        self.initialize()
        pattern = re.compile(re.escape(query.strip()), re.IGNORECASE)
        filters = {"$or": [{"code": pattern}, {"name": pattern}]}
        if assignee:
            filters["assignee"] = assignee
        return [self.public_project(document) for document in self.db.projects.find(filters).sort("updated_at", -1).limit(20)]

    @database_operation
    def tasks_for_projects(self, project_ids):
        self.initialize()
        if not project_ids:
            return []
        return [self.public(document) for document in self.db.tasks.find({"project_id": {"$in": list(project_ids)}})]

    @database_operation
    def link_task(self, task, project_id, actor=None):
        self.initialize()
        current = task.get("project_id")
        if current is not None and current != project_id:
            raise AppError("La tarea ya pertenece a otro proyecto. Desvincúlala primero.", 409)
        if current == project_id:
            return task
        now = datetime.now(timezone.utc)
        username = actor.get("username") if actor else "system"
        document = self.db.tasks.find_one_and_update(
            {"_id": task["id"], "revision": task["revision"], "$or": [{"project_id": {"$exists": False}}, {"project_id": None}]},
            {"$set": {"project_id": project_id, "revision": uuid4().hex, "updated_at": now, "updated_by": username},
             "$push": {"history": {"action": "task.project_link", "actor": username, "at": now,
                                    "changes": {"project_id": {"from": None, "to": project_id}}}}},
            return_document=ReturnDocument.AFTER)
        if document is None:
            raise AppError("La tarea cambió o ya pertenece a otro proyecto. Actualiza antes de reintentar.", 409)
        self.record_audit("task.project_link", actor, {"task_id": task["id"], "code": task.get("code"), "project_id": project_id})
        return self.public(document)

    @database_operation
    def unlink_task(self, task, project_id, actor=None):
        self.initialize()
        now = datetime.now(timezone.utc)
        username = actor.get("username") if actor else "system"
        document = self.db.tasks.find_one_and_update(
            {"_id": task["id"], "revision": task["revision"], "project_id": project_id},
            {"$unset": {"project_id": ""}, "$set": {"revision": uuid4().hex, "updated_at": now, "updated_by": username},
             "$push": {"history": {"action": "task.project_unlink", "actor": username, "at": now,
                                    "changes": {"project_id": {"from": project_id, "to": None}}}}},
            return_document=ReturnDocument.AFTER)
        if document is None:
            raise AppError("La tarea cambió o ya no pertenece al proyecto.", 409)
        self.record_audit("task.project_unlink", actor, {"task_id": task["id"], "code": task.get("code"), "project_id": project_id})
        return self.public(document)

    @database_operation
    def create(self, task, category, actor=None):
        self.initialize()
        document = self.encode(task)
        now = datetime.now(timezone.utc)
        username = actor.get("username") if actor else "system"
        document.update(_id=self._next("task_id"), code=self._code(category), revision=uuid4().hex,
                        category=category["id"], category_name=category["name"], created_at=now, updated_at=now,
                        created_by=username, updated_by=username,
                        history=[{"action":"task.create","actor":username,"at":now,"changes":{"code":None,"category":category["id"], "project_id": document.get("project_id"), "origin_development_id": {"from": None, "to": document.get("origin_development_id")}}}])
        self.db.tasks.insert_one(document)
        self.record_audit("task.create", actor, {"task_id": document["_id"], "code": document["code"], "project_id": document.get("project_id"), "origin_development_id": document.get("origin_development_id")})
        if document.get("origin_development_id") is not None:
            self.record_audit("task.origin_development_change", actor, {"task_id": document["_id"],
                "code": document["code"], "previous_development_id": None,
                "new_development_id": document["origin_development_id"]})
        return self.public(document)

    @database_operation
    def update(self, old, task, destination, actor=None):
        self.initialize()
        changes = self.encode(task)
        now = datetime.now(timezone.utc)
        username = actor.get("username") if actor else "system"
        changes.update(category=destination["id"], category_name=destination["name"], revision=uuid4().hex, updated_at=now, updated_by=username)
        if old["category"] != destination["id"]:
            changes["code"] = self._code(destination)
        history_changes = {key: {"from": old.get(key), "to": value}
                           for key, value in changes.items()
                           if key not in ("revision", "updated_at", "updated_by") and old.get(key) != value}
        document = self.db.tasks.find_one_and_update(
            {"_id": old["id"], "category": old["category"], "revision": old["revision"]},
            {"$set": changes, "$push": {"history": {"action": "task.update", "actor": username,
                                                       "at": now, "changes": history_changes}}},
            return_document=ReturnDocument.AFTER)
        if document is None:
            raise AppError("La tarea cambió desde que la abriste. Actualiza y vuelve a abrirla para conservar los cambios del otro usuario.", 409)
        audit_changes = {key: {"from": old.get(key), "to": self.public(document).get(key)}
                         for key in changes if key not in ("revision", "updated_at", "updated_by")
                         and old.get(key) != self.public(document).get(key)}
        self.record_audit("task.update", actor, {"task_id": document["_id"], "code": document["code"], "changes": audit_changes})
        if "origin_development_id" in audit_changes:
            self.record_audit("task.origin_development_change", actor, {"task_id": document["_id"],
                "code": document["code"], "previous_development_id": audit_changes["origin_development_id"]["from"],
                "new_development_id": audit_changes["origin_development_id"]["to"]})
        return self.public(document)

    @database_operation
    def reschedule(self, task, planned_start, planned_end, actor=None, trigger_code=""):
        """Mueve una tarea de la cola y registra el cambio con su responsable."""
        self.initialize()
        now = datetime.now(timezone.utc)
        username = actor.get("username") if actor else "system"
        revision = uuid4().hex
        changes = {"planned_start": {"from": task.get("planned_start"), "to": planned_start},
                   "planned_end": {"from": task.get("planned_end"), "to": planned_end}}
        document = self.db.tasks.find_one_and_update(
            {"_id": task["id"], "revision": task["revision"]},
            {"$set": {"planned_start": planned_start, "planned_end": planned_end,
                      "revision": revision, "updated_at": now, "updated_by": username},
             "$push": {"history": {"action": "task.reschedule", "actor": username, "at": now,
                                    "changes": changes, "trigger_code": trigger_code}}},
            return_document=ReturnDocument.AFTER)
        if document is None:
            raise AppError("Una tarea de la programación cambió durante el ajuste. Actualiza y vuelve a intentarlo.", 409)
        self.record_audit("task.reschedule", actor, {"task_id": task["id"], "code": task.get("code"),
                                                      "trigger_code": trigger_code, "changes": changes})
        return self.public(document)

    @database_operation
    def schedule_tasks(self, assignee, completed_statuses):
        self.initialize()
        query = {"assignee": assignee, "status": {"$nin": list(completed_statuses)}, "dead_time": {"$ne": True}}
        return [self.public(document) for document in self.db.tasks.find(query)]

    def record_audit(self, action, actor, details=None):
        try:
            self.db.audit.insert_one({"action":action, "actor": actor.get("username") if actor else "system",
                                      "actor_id": actor.get("id") if actor else None,
                                      "details": details or {}, "created_at": datetime.now(timezone.utc)})
        except PyMongoError:
            # La historia de tareas se almacena atómicamente en el propio documento.
            pass

    def close(self):
        if self.client is not None:
            self.client.close()

    @database_operation
    def import_records(self, records, apply=False):
        """Importación explícita e idempotente; no sobrescribe documentos existentes."""
        self.initialize()
        seen = set()
        pending = []
        skipped = 0
        maxima = {}
        for record in records:
            category = self.category(record["task"]["category"])
            if self.db.tasks.find_one({"migration_key": record["migration_key"]}):
                skipped += 1
                continue
            code = record["task"].get("code", "").strip()
            if code:
                pattern = re.fullmatch(re.escape(category["code_prefix"]) + r"(\d+)", code)
                if not pattern:
                    raise AppError(f"Código incompatible con la categoría: {code}. La importación se canceló antes de insertar tareas.", 409)
                if code in seen or self.db.tasks.find_one({"code": code}):
                    raise AppError(f"El código {code} está repetido o ya existe en MongoDB. No se sobrescribirá.", 409)
                seen.add(code)
                maxima[category["id"]] = max(maxima.get(category["id"], 0), int(pattern[1]))
            pending.append(record)
        if not apply:
            return {"pending": len(pending), "already_imported": skipped, "inserted": 0}
        for category_id, maximum in maxima.items():
            self.db.counters.update_one({"_id": "code:" + category_id}, {"$max": {"value": maximum}}, upsert=True)
        inserted = 0
        for record in pending:
            task = record["task"]
            category = self.category(task["category"])
            document = self.encode(task)
            document.update(_id=self._next("task_id"), code=task.get("code") or self._code(category),
                            category_name=category["name"], migration_key=record["migration_key"],
                            legacy=record["legacy"], revision=uuid4().hex,
                            created_at=datetime.now(timezone.utc), updated_at=datetime.now(timezone.utc))
            try:
                self.db.tasks.insert_one(document)
                inserted += 1
            except DuplicateKeyError:
                if self.db.tasks.find_one({"migration_key": record["migration_key"]}):
                    skipped += 1
                else:
                    raise
        return {"pending": 0, "already_imported": skipped, "inserted": inserted}
