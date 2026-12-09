"""Casos de uso de tareas sobre MongoDB; usa las validaciones actuales."""
from decimal import Decimal
import threading
from .domain import AppError, parameters, validate_task, numeric_priority
from .service import today_co
from .calendar_co import business_end, holidays, next_business_day
from .auth import actor_assignee


class MongoTaskService:
    def __init__(self, store, config_loader=parameters, file_service=None):
        self.store = store
        self.config_loader = config_loader
        self._schedule_lock = threading.RLock()
        self.file_service = file_service

    def public_config(self):
        calendar = [day.isoformat() for year in range(1900, 2091) for day in sorted(holidays(year))]
        return {**self.config_loader(), "categories": self.store.categories(), "storage": "mongodb", "holidays": calendar}

    def list_tasks(self):
        tasks = self.store.list_tasks()
        def order(task):
            try:
                return Decimal(numeric_priority(task.get("priority", "")))
            except AppError:
                return Decimal("-Infinity")
        completed = set(self.config_loader()["completed_statuses"])
        active = [task for task in tasks if task.get("status") not in completed]
        finished = [task for task in tasks if task.get("status") in completed]
        finished.sort(key=lambda task: task.get("actual_end") or task.get("updated_at") or task.get("created_at") or "", reverse=True)
        tasks = active + finished[:10]
        tasks.sort(key=order, reverse=True)
        return {"tasks": tasks, "warnings": []}

    def search_developments(self, query, project_id=None):
        if not isinstance(query, str) or len(query.strip()) < 2:
            return []
        if project_id is not None and type(project_id) is not int:
            raise AppError("Referencia de proyecto inválida.")
        return self.store.search_developments(query, project_id)

    def search_tasks(self, query, actor=None):
        if not isinstance(query, str) or len(query.strip()) < 2:
            return []
        if actor and actor.get("role") != "admin":
            assignee = actor_assignee(actor, self.config_loader()["people"])
            return self.store.search_tasks(query, assignee) if assignee else []
        return self.store.search_tasks(query)

    def task_relations(self, category_id, task_id):
        task = self.store.get(category_id, task_id)
        if not task:
            raise AppError("La tarea no existe.", 404)
        if task.get("category") == "desarrollo":
            return {"task": task, "origin_development": None, "related_errors": self.store.related_errors(task["id"])}
        origin = self.store.get_task_by_id(task.get("origin_development_id")) if task.get("origin_development_id") else None
        if origin and origin.get("category") != "desarrollo":
            origin = None
        return {"task": task, "origin_development": origin, "related_errors": []}

    def quality_statistics(self):
        return self.store.quality_statistics(self.config_loader()["completed_statuses"])

    def _apply_origin_development(self, payload, task, destination, old=None):
        value_supplied = "origin_development_id" in payload
        value = payload.get("origin_development_id") if value_supplied else old.get("origin_development_id") if old else None
        if value in ("", None):
            value = None
        elif type(value) is not int:
            raise AppError("La referencia al desarrollo de origen no es válida.")
        if destination["id"] != "error":
            if value is not None and value_supplied:
                raise AppError("Solo las tareas de error pueden relacionarse con un desarrollo.")
            if old and old.get("origin_development_id") is not None:
                task["origin_development_id"] = None
            return
        if value is None:
            if value_supplied:
                task["origin_development_id"] = None
            return
        if old and value == old.get("id"):
            raise AppError("Una tarea no puede relacionarse consigo misma.")
        development = self.store.get_task_by_id(value)
        if not development or development.get("category") != "desarrollo":
            raise AppError("Selecciona una tarea válida de la categoría Desarrollo.")
        task["origin_development_id"] = value

    def create_task(self, payload, actor=None):
        with self._schedule_lock:
            config = self.config_loader()
            task = validate_task(payload, config)
            if actor is not None and task.get("status") == "SUBIDA":
                raise AppError("Una tarea solo puede entrar en Subida al confirmar una solicitud de subida.", 403)
            if actor is not None and actor.get("role") != "admin":
                responsible = actor_assignee(actor, config["people"])
                if not responsible or task.get("assignee") != responsible:
                    raise AppError("Solo puedes crear tareas asignadas a tu usuario.", 403)
                if task.get("status") != "PENDIENTE":
                    raise AppError("Los usuarios deben registrar las tareas inicialmente como Pendiente.", 403)
            category = self.store.category(payload.get("category"))
            self._apply_origin_development(payload, task, category)
            project_id = payload.get("project_id")
            if project_id is not None:
                if type(project_id) is not int:
                    raise AppError("Referencia de proyecto inválida.")
                project = self.store.get_project(project_id)
                if not project:
                    raise AppError("El proyecto no existe.", 404)
                if project.get("assignee") != task.get("assignee"):
                    raise AppError("La tarea y el proyecto deben tener el mismo responsable.", 409)
                task["project_id"] = project_id
            if task["status"] in config["started_statuses"]:
                task["actual_start"] = today_co()
            if task["status"] in config["completed_statuses"]:
                task["actual_end"] = today_co()
            created = self.store.create(task, category, actor)
            self._cascade_after(created, actor)
            return created

    def update_task(self, category_id, task_id, payload, actor=None, transition_source=None):
        with self._schedule_lock:
            return self._update_task(category_id, task_id, payload, actor, transition_source)

    def _update_task(self, category_id, task_id, payload, actor=None, transition_source=None):
        if not isinstance(payload, dict) or not isinstance(payload.get("revision"), str):
            raise AppError("Falta la versión de la tarea. Actualiza el tablero.", 409)
        if actor is not None and actor.get("role") != "admin" and any(field in payload for field in ("actual_start", "actual_end")):
            raise AppError("Solo un administrador puede cambiar manualmente las fechas reales.", 403)
        old = self.store.get(category_id, task_id)
        if not old or old["revision"] != payload["revision"]:
            raise AppError("La tarea cambió o se movió. Actualiza el tablero y vuelve a abrirla.", 409)
        if actor is not None and actor.get("role") != "admin":
            responsible = actor_assignee(actor, self.config_loader()["people"])
            if not responsible or responsible != old.get("assignee"):
                raise AppError("Solo puedes modificar tareas asignadas a tu usuario.", 403)
            if "assignee" in payload and payload.get("assignee") != old.get("assignee"):
                raise AppError("Solo un administrador puede cambiar el responsable de una tarea.", 403)
        if "status" in payload and payload.get("status") != old.get("status"):
            current, target = old.get("status"), payload.get("status")
            if transition_source == "upload_confirmation":
                if actor is None or actor.get("role") != "admin" or current != "POR SUBIR" or target != "SUBIDA":
                    raise AppError("La transición de subida no es válida.", 409)
            elif target == "SUBIDA":
                raise AppError("El estado Subida solo se establece al confirmar una solicitud de subida.", 403)
            elif actor is not None:
                allowed = {
                    "PENDIENTE": {"EN CURSO"},
                    "EN CURSO": {"EN PRUEBAS"},
                    "POR SUBIR": {"TERMINADO"},
                    "SUBIDA": {"TERMINADO"},
                }
                print("actor transitions:", actor.get("role") )
                if actor.get("role") != "admin":
                    # allowed["EN PRUEBAS"] = {"POR SUBIR","EN CURSO"}
                    # allowed["EN PAUSA"] = {"PENDIENTE", "EN CURSO", "EN PRUEBAS", "POR SUBIR", "TERMINADO"}
                    # for source in ("PENDIENTE", "EN CURSO", "EN PRUEBAS", "POR SUBIR"):
                    #     allowed[source].add("EN PAUSA")
                    #     allowed[source].add("EN PAUSA")
                    if target not in allowed.get(current, set()):
                        raise AppError(f"No tienes permiso para cambiar una tarea de {current} a {target}.", 403)
        if old.get("project_id") and "assignee" in payload:
            project = self.store.get_project(old["project_id"])
            if project and payload.get("assignee") != project.get("assignee"):
                raise AppError("Desvincula la tarea del proyecto antes de cambiar su responsable.", 409)
        config = self.config_loader()
        destination = self.store.category(payload.get("category", category_id))
        if old.get("category") == "desarrollo" and destination["id"] != "desarrollo" and self.store.count_related_errors(old["id"]):
            raise AppError("No puedes cambiar la categoría de un desarrollo que tiene errores asociados.", 409)
        task = validate_task(payload, config, old)
        self._apply_origin_development(payload, task, destination, old)
        if task["status"] != old["status"]:
            if task["status"] in config["started_statuses"] and not task["actual_start"] and "actual_start" not in payload:
                task["actual_start"] = today_co()
            if task["status"] in config["completed_statuses"] and not task["actual_end"] and "actual_end" not in payload:
                task["actual_end"] = today_co()
        updated = self.store.update(old, task, destination, actor)
        if self.file_service and updated.get("status") in config["completed_statuses"] and old.get("status") not in config["completed_statuses"]:
            self.file_service.release_task_files(updated, actor)
        scheduling_fields = {"priority", "planned_start", "planned_end", "estimated_days", "end_mode", "assignee", "dead_time"}
        if scheduling_fields.intersection(payload):
            self._cascade_after(updated, actor, reflow_dead="dead_time" in payload and bool(updated.get("dead_time")))
        return updated

    def _cascade_after(self, anchor, actor=None, reflow_dead=False):
        """Encadena las tareas activas del responsable después de la tarea modificada."""
        config = self.config_loader()
        if anchor.get("status") in config["completed_statuses"]:
            return
        tasks = self.store.schedule_tasks(anchor.get("assignee"), config["completed_statuses"])
        def key(task):
            try:
                priority = Decimal(numeric_priority(task.get("priority", "")))
            except AppError:
                priority = Decimal("-Infinity")
            return (-priority, task.get("id", 0))
        tasks.sort(key=key)
        if anchor.get("dead_time"):
            if not reflow_dead:
                return
            anchor_key = key(anchor)
            previous = [task for task in tasks if key(task) < anchor_key]
            following = [task for task in tasks if key(task) > anchor_key]
            if not following:
                return
            if previous:
                previous_end = previous[-1]["planned_end"]
                first_start = next_business_day(previous_end)
            else:
                first_start = anchor["planned_start"]
            for index, task in enumerate(following):
                start = first_start if index == 0 else next_business_day(previous_end)
                end = business_end(start, int(task["estimated_days"]))
                if task.get("planned_start") != start or task.get("planned_end") != end:
                    self.store.reschedule(task, start, end, actor, anchor.get("code"))
                previous_end = end
            return
        position = next((index for index, task in enumerate(tasks) if task.get("id") == anchor.get("id")), None)
        if position is None:
            return
        previous_end = anchor["planned_end"]
        for task in tasks[position + 1:]:
            start = next_business_day(previous_end)
            end = business_end(start, int(task["estimated_days"]))
            if task.get("planned_start") != start or task.get("planned_end") != end:
                self.store.reschedule(task, start, end, actor, anchor.get("code"))
            previous_end = end
