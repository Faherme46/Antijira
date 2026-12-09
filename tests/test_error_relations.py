import json
import threading
import unittest
from http.server import ThreadingHTTPServer
from urllib.request import urlopen

import mongomock

from antijira.domain import AppError, parameters
from antijira.mongo_service import MongoTaskService
from antijira.mongodb import MongoStore
from app import make_handler


def payload(category="desarrollo", name="Trabajo", assignee=None, status=None):
    config = parameters()
    return {"category": category, "name": name, "module": "CARTERA", "description": "",
            "requirements": "", "priority": "5", "complexity": config["complexities"][0],
            "status": status or config["statuses"][0], "assignee": assignee or config["people"][0],
            "estimated_days": 2, "planned_start": "2026-11-17", "end_mode": "auto", "dead_time": False}


class ErrorRelationTests(unittest.TestCase):
    def setUp(self):
        self.db = mongomock.MongoClient().antijira_error_relations
        self.store = MongoStore(database=self.db)
        self.service = MongoTaskService(self.store)
        self.actor = {"id": 1, "username": "admin", "role": "admin"}

    def test_error_origin_is_optional_and_old_errors_remain_valid(self):
        error = self.service.create_task(payload("error", "Error sin origen"), self.actor)
        self.assertNotIn("origin_development_id", error)
        edited = self.service.update_task("error", error["id"], {"revision": error["revision"], "name": "Error antiguo corregido"}, self.actor)
        self.assertNotIn("origin_development_id", edited)

    def test_link_multiple_errors_and_preserve_individual_properties(self):
        development = self.service.create_task(payload(name="Desarrollo base"), self.actor)
        first = self.service.create_task({**payload("error", "Primer error"), "origin_development_id": development["id"]}, self.actor)
        second = self.service.create_task({**payload("error", "Segundo error"), "origin_development_id": development["id"]}, self.actor)
        before = {key: first[key] for key in ("assignee", "priority", "status", "planned_start", "planned_end", "project_id") if key in first}
        updated = self.service.update_task("error", first["id"], {"revision": first["revision"], "origin_development_id": None}, self.actor)
        after = {key: updated[key] for key in before}
        self.assertEqual(before, after)
        self.assertIsNone(updated["origin_development_id"])
        relations = self.service.task_relations("desarrollo", development["id"])
        self.assertEqual([item["id"] for item in relations["related_errors"]], [second["id"]])
        audit = self.db.audit.find_one({"action": "task.origin_development_change", "details.new_development_id": None})
        self.assertEqual((audit["actor"], audit["details"]["previous_development_id"], audit["details"]["new_development_id"]),
                         ("admin", development["id"], None))

    def test_only_developments_can_be_origins_and_self_relation_is_rejected(self):
        development = self.service.create_task(payload(name="Desarrollo"), self.actor)
        error = self.service.create_task(payload("error", "Error"), self.actor)
        with self.assertRaises(AppError):
            self.service.create_task({**payload("error", "Origen inválido"), "origin_development_id": error["id"]}, self.actor)
        with self.assertRaises(AppError):
            self.service.update_task("desarrollo", development["id"], {"revision": development["revision"],
                "category": "error", "origin_development_id": development["id"]}, self.actor)

    def test_development_with_errors_cannot_stop_being_a_development(self):
        development = self.service.create_task(payload(name="Desarrollo"), self.actor)
        self.service.create_task({**payload("error", "Error"), "origin_development_id": development["id"]}, self.actor)
        with self.assertRaises(AppError):
            self.service.update_task("desarrollo", development["id"], {"revision": development["revision"], "category": "error"}, self.actor)

    def test_quality_statistics_distinguish_development_and_correction_owner(self):
        people = parameters()["people"]
        project = self.store.create_project({"name":"Proyecto calidad", "description":"", "assignee":people[0]}, self.actor)
        development = self.service.create_task({**payload(name="Desarrollo", assignee=people[0]), "project_id":project["id"]}, self.actor)
        self.service.create_task({**payload("error", "Error vinculado", assignee=people[1]),
                                  "origin_development_id": development["id"]}, self.actor)
        self.service.create_task(payload("error", "Error desconocido", assignee=people[1], status="TERMINADO"), self.actor)
        stats = self.service.quality_statistics()
        self.assertEqual(stats["summary"], {"developments": 1, "errors": 2, "linked_errors": 1,
            "unknown_origin": 1, "developments_with_errors": 1, "error_rate": 100.0})
        development_owner = next(item for item in stats["development_owners"] if item["assignee"] == people[0])
        correction_owner = next(item for item in stats["correction_owners"] if item["assignee"] == people[1])
        self.assertEqual((development_owner["linked_errors"], development_owner["developments_with_errors"], development_owner["projects"]), (1, 1, 1))
        self.assertEqual((correction_owner["errors"], correction_owner["pending"], correction_owner["completed"]), (2, 1, 1))
        self.assertEqual((stats["projects"][0]["id"], stats["projects"][0]["error_count"], stats["projects"][0]["development_count"]), (project["id"], 1, 1))

    def test_search_relations_and_statistics_http_endpoints(self):
        person = parameters()["people"][0]
        project = self.store.create_project({"name":"Proyecto buscador", "description":"", "assignee":person}, self.actor)
        development = self.service.create_task({**payload(name="Buscador de cartera"), "project_id":project["id"]}, self.actor)
        self.service.create_task({**payload("error", "Error HTTP"), "origin_development_id": development["id"]}, self.actor)
        self.service.create_task(payload(name="Buscador cartera fuera del proyecto"), self.actor)
        server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(self.service))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f"http://127.0.0.1:{server.server_port}"
        try:
            with urlopen(base + "/api/developments/search?q=cartera") as response:
                self.assertEqual(len(json.load(response)["developments"]), 2)
            with urlopen(base + f"/api/developments/search?q=cartera&project_id={project['id']}") as response:
                self.assertEqual([item["id"] for item in json.load(response)["developments"]], [development["id"]])
            with urlopen(base + f"/api/tasks/desarrollo/{development['id']}/relations") as response:
                self.assertEqual(len(json.load(response)["related_errors"]), 1)
            with urlopen(base + "/api/quality-stats") as response:
                self.assertEqual(json.load(response)["summary"]["linked_errors"], 1)
        finally:
            server.shutdown(); server.server_close(); thread.join()


if __name__ == "__main__":
    unittest.main()
