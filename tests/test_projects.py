import unittest
import json
import threading
from unittest.mock import patch
from http.server import ThreadingHTTPServer
from urllib.request import Request, urlopen

import mongomock

from antijira.domain import AppError, parameters
from antijira.mongodb import MongoStore
from antijira.mongo_service import MongoTaskService
from antijira.project_service import ProjectService
from app import make_handler


def task_payload(assignee=None, priority="5"):
    config = parameters()
    return {"category":"desarrollo", "name":"Tarea de proyecto", "module":"CARTERA",
            "description":"", "requirements":"", "priority":priority,
            "complexity":config["complexities"][0], "status":config["statuses"][0],
            "assignee":assignee or config["people"][0], "estimated_days":2,
            "planned_start":"2026-11-17", "end_mode":"auto", "dead_time":False}


class ProjectTests(unittest.TestCase):
    def setUp(self):
        self.db = mongomock.MongoClient().antijira_projects
        self.store = MongoStore(database=self.db)
        self.tasks = MongoTaskService(self.store)
        self.projects = ProjectService(self.store, self.tasks)
        self.actor = {"id":1, "username":"admin", "role":"admin"}
        self.person = parameters()["people"][0]

    def create_project(self, name="Portal"):
        return self.projects.create_project({"name":name, "description":"Proyecto principal", "assignee":self.person}, self.actor)

    def finish_task(self, task):
        transitions = ["EN CURSO", "EN PRUEBAS", "POR SUBIR", "TERMINADO"]
        start = transitions.index(task["status"]) + 1 if task["status"] in transitions else 0
        for status in transitions[start:]:
            task = self.tasks.update_task(task["category"], task["id"], {"revision":task["revision"], "status":status}, self.actor)
        return task

    def test_create_edit_and_independent_codes(self):
        first = self.create_project()
        second = self.create_project("Integración")
        self.assertEqual((first["code"], second["code"]), ("PR-001", "PR-002"))
        self.assertEqual((first["status"], first["task_count"], first["planned_start"]), ("Pendiente", 0, ""))
        edited = self.projects.update_project(first["id"], {"revision":first["revision"], "name":"Portal renovado"}, self.actor)
        self.assertEqual(edited["name"], "Portal renovado")
        self.assertEqual(self.db.audit.count_documents({"action":{"$in":["project.create","project.update"]}}), 3)
        with self.assertRaises(AppError):
            self.projects.update_project(first["id"], {"revision":edited["revision"], "status":"Terminado"}, self.actor)

    def test_link_unlink_without_changing_task_or_duplicating_it(self):
        project = self.create_project()
        task = self.tasks.create_task(task_payload(), self.actor)
        original_dates = (task["planned_start"], task["planned_end"])
        linked = self.projects.link_task(project["id"], task["id"], self.actor)
        self.assertEqual(linked["project_id"], project["id"])
        self.assertEqual((linked["planned_start"], linked["planned_end"]), original_dates)
        self.assertEqual(self.db.tasks.count_documents({"_id":task["id"]}), 1)
        unlinked = self.projects.unlink_task(project["id"], task["id"], self.actor)
        self.assertNotIn("project_id", unlinked)
        self.assertEqual(self.db.tasks.count_documents({"_id":task["id"]}), 1)

    def test_project_rejects_wrong_responsible_and_second_project(self):
        project = self.create_project()
        other_person = parameters()["people"][1]
        task = self.tasks.create_task(task_payload(other_person), self.actor)
        with self.assertRaises(AppError):
            self.projects.link_task(project["id"], task["id"], self.actor)
        compatible = self.tasks.create_task(task_payload(), self.actor)
        self.projects.link_task(project["id"], compatible["id"], self.actor)
        second = self.create_project("Otro")
        with self.assertRaises(AppError):
            self.projects.link_task(second["id"], compatible["id"], self.actor)

    def test_calculated_dates_status_and_progress_follow_tasks(self):
        project = self.create_project()
        first = self.projects.create_task(project["id"], task_payload(priority="8"), self.actor)
        second = self.projects.create_task(project["id"], {**task_payload(priority="2"), "name":"Segunda", "planned_start":"2026-12-01"}, self.actor)
        pending = self.projects.get_project(project["id"])
        self.assertEqual((pending["status"], pending["task_count"], pending["progress"]), ("Pendiente", 2, 0))
        self.assertEqual(pending["planned_start"], min(first["planned_start"], second["planned_start"]))
        with patch("antijira.mongo_service.today_co", return_value="2026-11-18"):
            first = self.tasks.update_task(first["category"], first["id"], {"revision":first["revision"], "status":"EN CURSO"}, self.actor)
        running = self.projects.get_project(project["id"])
        self.assertEqual((running["status"], running["actual_start"]), ("En curso", "2026-11-18"))
        first = self.finish_task(first)
        halfway = self.projects.get_project(project["id"])
        self.assertEqual((halfway["completed_task_count"], halfway["progress"], halfway["actual_end"]), (1, 50, ""))
        current_second = self.store.get_task_by_id(second["id"])
        second = self.finish_task(current_second)
        done = self.projects.get_project(project["id"])
        self.assertEqual((done["status"], done["progress"]), ("Terminado", 100))
        self.assertTrue(done["actual_end"])

    def test_linked_task_cannot_change_responsible(self):
        project = self.create_project()
        task = self.projects.create_task(project["id"], task_payload(), self.actor)
        with self.assertRaises(AppError):
            self.tasks.update_task(task["category"], task["id"], {"revision":task["revision"], "assignee":parameters()["people"][1]}, self.actor)

    def test_search_projects_and_compatible_tasks_by_code_or_text(self):
        portal = self.create_project("Portal Alpha")
        self.create_project("Migracion contable")
        by_code = self.projects.search(portal["code"])
        by_name = self.projects.search("alpha", self.person)
        self.assertEqual([item["id"] for item in by_code], [portal["id"]])
        self.assertEqual([item["id"] for item in by_name], [portal["id"]])

        matching = self.tasks.create_task({**task_payload(), "name":"Ajustar buscador"}, self.actor)
        other_person = parameters()["people"][1]
        self.tasks.create_task({**task_payload(other_person), "name":"Ajustar buscador externo"}, self.actor)
        by_task_code = self.projects.candidates(portal["id"], matching["code"])
        by_task_name = self.projects.candidates(portal["id"], "buscador")
        by_task_module = self.projects.candidates(portal["id"], "cartera")
        self.assertEqual([item["id"] for item in by_task_code], [matching["id"]])
        self.assertEqual([item["id"] for item in by_task_name], [matching["id"]])
        self.assertEqual([item["id"] for item in by_task_module], [matching["id"]])

        self.projects.link_task(portal["id"], matching["id"], self.actor)
        self.assertEqual(self.projects.candidates(portal["id"], "buscador"), [])

    def test_project_http_routes_and_csrf(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(self.tasks, None, self.projects))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f"http://127.0.0.1:{server.server_port}"
        try:
            with urlopen(base + "/api/config") as response:
                token = json.load(response)["csrf_token"]
            headers = {"Content-Type":"application/json", "X-CSRF-Token":token}
            body = json.dumps({"name":"Proyecto HTTP", "description":"", "assignee":self.person}).encode()
            with urlopen(Request(base + "/api/projects", body, headers, method="POST")) as response:
                project = json.load(response)["project"]
            with urlopen(base + "/api/projects") as response:
                self.assertEqual(json.load(response)["projects"][0]["code"], project["code"])
            with urlopen(base + "/api/projects/search?q=Proyecto%20HTTP") as response:
                self.assertEqual(json.load(response)["projects"][0]["id"], project["id"])
            task = self.tasks.create_task(task_payload(), self.actor)
            with urlopen(base + f"/api/projects/{project['id']}/candidates?q={task['code']}") as response:
                self.assertEqual(json.load(response)["tasks"][0]["id"], task["id"])
            link = json.dumps({"task_id":task["id"]}).encode()
            with urlopen(Request(base + f"/api/projects/{project['id']}/tasks", link, headers, method="POST")) as response:
                self.assertEqual(json.load(response)["task"]["project_id"], project["id"])
            with urlopen(base + f"/api/projects/{project['id']}/tasks") as response:
                self.assertEqual(len(json.load(response)["tasks"]), 1)
        finally:
            server.shutdown(); server.server_close(); thread.join()


if __name__ == "__main__":
    unittest.main()
