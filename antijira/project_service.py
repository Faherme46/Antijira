"""Casos de uso de proyectos, calculados a partir de sus tareas vinculadas."""
from collections import defaultdict

from .domain import AppError, parameters


class ProjectService:
    def __init__(self, store, task_service, config_loader=parameters):
        self.store = store
        self.task_service = task_service
        self.config_loader = config_loader

    def _validate(self, payload, existing=None):
        if not isinstance(payload, dict):
            raise AppError("Envía un objeto JSON con los datos del proyecto.")
        if "status" in payload:
            raise AppError("El estado del proyecto se calcula desde sus tareas y no puede cambiarse manualmente.")
        project = dict(existing or {})
        if existing is None or "name" in payload:
            name = payload.get("name", "")
            if not isinstance(name, str) or not 3 <= len(name.strip()) <= 300:
                raise AppError("El nombre del proyecto debe tener entre 3 y 300 caracteres.")
            project["name"] = name.strip()
        if existing is None or "description" in payload:
            description = payload.get("description", "")
            if not isinstance(description, str) or len(description.strip()) > 15000:
                raise AppError("La descripción del proyecto admite máximo 15000 caracteres.")
            project["description"] = description.strip()
        if existing is None or "assignee" in payload:
            assignee = payload.get("assignee")
            if assignee not in self.config_loader()["people"]:
                raise AppError("Selecciona un responsable válido para el proyecto.")
            project["assignee"] = assignee
        return {key: project[key] for key in ("name", "description", "assignee")}

    def _decorate(self, project, tasks):
        config = self.config_loader()
        completed = set(config["completed_statuses"])
        total = len(tasks)
        finished = sum(task.get("status") in completed for task in tasks)
        planned_starts = [task.get("planned_start") for task in tasks if task.get("planned_start")]
        planned_ends = [task.get("planned_end") for task in tasks if task.get("planned_end")]
        actual_starts = [task.get("actual_start") for task in tasks if task.get("actual_start")]
        actual_ends = [task.get("actual_end") for task in tasks if task.get("actual_end")]
        activity = any(task.get("actual_start") or task.get("actual_end") or task.get("status") != config["statuses"][0] for task in tasks)
        if total and finished == total:
            status = "Terminado"
        elif activity:
            status = "En curso"
        else:
            status = "Pendiente"
        task_updates = [task.get("updated_at") for task in tasks if task.get("updated_at")]
        return {**project,
                "status": status,
                "planned_start": min(planned_starts) if planned_starts else "",
                "planned_end": max(planned_ends) if planned_ends else "",
                "actual_start": min(actual_starts) if actual_starts else "",
                "actual_end": max(actual_ends) if total and finished == total and actual_ends else "",
                "task_count": total,
                "completed_task_count": finished,
                "estimated_days": sum(int(task.get("estimated_days") or 0) for task in tasks),
                "progress": round(finished * 100 / total, 2) if total else 0,
                "last_modified": max([project.get("updated_at", ""), *task_updates])}

    def list_projects(self):
        projects = self.store.list_projects()
        task_groups = defaultdict(list)
        for task in self.store.tasks_for_projects(project["id"] for project in projects):
            task_groups[task.get("project_id")].append(task)
        return [self._decorate(project, task_groups[project["id"]]) for project in projects]

    def get_project(self, project_id):
        project = self.store.get_project(project_id)
        if not project:
            raise AppError("El proyecto no existe.", 404)
        return self._decorate(project, self.store.project_tasks(project_id))

    def create_project(self, payload, actor=None):
        return self._decorate(self.store.create_project(self._validate(payload), actor), [])

    def update_project(self, project_id, payload, actor=None):
        old = self.store.get_project(project_id)
        if not old:
            raise AppError("El proyecto no existe.", 404)
        if not isinstance(payload.get("revision"), str) or payload["revision"] != old.get("revision"):
            raise AppError("El proyecto cambió. Actualiza antes de guardar.", 409)
        changes = self._validate(payload, old)
        tasks = self.store.project_tasks(project_id)
        if changes["assignee"] != old["assignee"] and tasks:
            raise AppError("Desvincula las tareas o cambia primero sus responsables antes de cambiar el responsable del proyecto.", 409)
        return self._decorate(self.store.update_project(old, changes, actor), tasks)

    def list_tasks(self, project_id):
        project = self.get_project(project_id)
        return {"project": project, "tasks": self.store.project_tasks(project_id)}

    def candidates(self, project_id, query=""):
        project = self.store.get_project(project_id)
        if not project:
            raise AppError("El proyecto no existe.", 404)
        return self.store.project_candidates(project["assignee"], query)

    def search(self, query, assignee=None):
        if not isinstance(query, str) or len(query.strip()) < 2:
            return []
        if assignee and assignee not in self.config_loader()["people"]:
            raise AppError("Responsable inválido.")
        return self.store.search_projects(query, assignee)

    def link_task(self, project_id, task_id, actor=None):
        project = self.store.get_project(project_id)
        task = self.store.get_task_by_id(task_id)
        if not project:
            raise AppError("El proyecto no existe.", 404)
        if not task:
            raise AppError("La tarea no existe.", 404)
        if task.get("assignee") != project.get("assignee"):
            raise AppError("La tarea y el proyecto deben tener el mismo responsable.", 409)
        return self.store.link_task(task, project_id, actor)

    def unlink_task(self, project_id, task_id, actor=None):
        project = self.store.get_project(project_id)
        task = self.store.get_task_by_id(task_id)
        if not project:
            raise AppError("El proyecto no existe.", 404)
        if not task or task.get("project_id") != project_id:
            raise AppError("La tarea no pertenece al proyecto.", 404)
        return self.store.unlink_task(task, project_id, actor)

    def create_task(self, project_id, payload, actor=None):
        project = self.store.get_project(project_id)
        if not project:
            raise AppError("El proyecto no existe.", 404)
        data = dict(payload)
        data["project_id"] = project_id
        data["assignee"] = project["assignee"]
        return self.task_service.create_task(data, actor)
