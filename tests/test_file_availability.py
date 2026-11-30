import io
import json
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from http.server import ThreadingHTTPServer
from urllib.request import Request, urlopen

import mongomock

from antijira.domain import AppError, parameters
from antijira.file_availability import FileAvailabilityService
from antijira.file_catalog import ExternalFileCatalog, normalize_external_path
from antijira.file_transfer import ScpCommandBuilder
from antijira.mongo_service import MongoTaskService
from antijira.mongodb import MongoStore
from antijira.notifications import NotificationService
from app import make_handler


class Response(io.BytesIO):
    def __enter__(self): return self
    def __exit__(self, *args): self.close()


class FakeCatalog:
    data = [{"name":"app", "path":"app", "type":"folder"},
            {"name":"uno.php", "path":"app/uno.php", "type":"file"},
            {"name":"dos.js", "path":"app/dos.js", "type":"file"}]
    def items(self, force=False): return list(self.data)
    def tree(self, force=False):
        return [{**self.data[0], "children":[{**item, "children":[]} for item in self.data[1:]]}]


def task_payload(name="Desarrollo", assignee=None):
    config = parameters()
    return {"category":"desarrollo", "name":name, "module":"CARTERA", "description":"",
            "requirements":"", "priority":"5", "complexity":config["complexities"][0],
            "status":config["statuses"][0], "assignee":assignee or config["people"][0], "estimated_days":2,
            "planned_start":"2026-11-17", "end_mode":"auto", "dead_time":False}


class FileCatalogTests(unittest.TestCase):
    def test_local_source_file_uses_the_same_observed_contract(self):
        payload = [{"name":"app", "path":"app", "type":"folder"},
                   {"name":"local.js", "path":"app/local.js", "type":""}]
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            (base / "catalog.json").write_text(json.dumps(payload), encoding="utf-8")
            config = base / "files.json"
            config.write_text(json.dumps({"source_file":"catalog.json"}), encoding="utf-8")
            self.assertEqual(ExternalFileCatalog(config).items()[1]["path"], "app/local.js")

    def test_real_contract_is_normalized_and_nested(self):
        payload = [{"name":"app", "path":"app", "type":"folder"},
                   {"name":"archivo.php", "path":"app\\archivo.php", "type":""}]
        with tempfile.TemporaryDirectory() as folder:
            config = Path(folder) / "files.json"
            config.write_text(json.dumps({"endpoint":"https://example.test/files"}), encoding="utf-8")
            catalog = ExternalFileCatalog(config, opener=lambda request, timeout: Response(json.dumps(payload).encode()))
            tree = catalog.tree()
            self.assertEqual(tree[0]["children"][0], {"name":"archivo.php", "path":"app/archivo.php", "type":"file", "children":[]})

    def test_invalid_contract_and_unsafe_paths_are_rejected(self):
        with self.assertRaises(AppError): normalize_external_path("../secret.php")
        with tempfile.TemporaryDirectory() as folder:
            config = Path(folder) / "files.json"
            config.write_text(json.dumps({"endpoint":"https://example.test/files"}), encoding="utf-8")
            catalog = ExternalFileCatalog(config, opener=lambda request, timeout: Response(b'{"items":[]}'))
            with self.assertRaises(AppError): catalog.items()


class FileTransferTests(unittest.TestCase):
    def test_scp_command_preserves_relative_directories_and_quotes_arguments(self):
        config = {"protocol":"scp", "executable":"scp", "identity_file":"contoda.pem",
            "source_root":"/var/www/pre", "destination_user":"ubuntu",
            "destination_host":"50.17.233.172", "destination_root":"/var/www/html"}
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "transfer.json"
            path.write_text(json.dumps(config), encoding="utf-8")
            result = ScpCommandBuilder(path).build(["modules/informes/reporte.php", "index.php"])
        self.assertEqual(result["commands"], [
            'scp -i "contoda.pem" "/var/www/pre/modules/informes/reporte.php" "ubuntu@50.17.233.172:/var/www/html/modules/informes"',
            'scp -i "contoda.pem" "/var/www/pre/index.php" "ubuntu@50.17.233.172:/var/www/html"'])
        self.assertEqual(result["file_count"], 2)


class FileAvailabilityTests(unittest.TestCase):
    def setUp(self):
        self.db = mongomock.MongoClient().antijira_files
        self.store = MongoStore(database=self.db)
        self.tasks = MongoTaskService(self.store)
        self.notifications = NotificationService(self.store)
        self.files = FileAvailabilityService(self.store, FakeCatalog(), parameters, notifications=self.notifications)
        self.files.task_service = self.tasks
        self.tasks.file_service = self.files
        people = parameters()["people"]
        self.actor = {"id":1, "username":"ana", "role":"user", "assignee":people[0]}
        self.other = {"id":2, "username":"bruno", "role":"user", "assignee":people[1]}
        self.third = {"id":3, "username":"carla", "role":"user", "assignee":people[2]}
        for user in (self.actor, self.other, self.third):
            self.db.users.insert_one({"_id":user["id"], "username":user["username"], "username_key":user["username"], "active":True})
        self.task = self.tasks.create_task(task_payload(), self.actor)

    def prepare_upload_task(self, paths=None):
        paths = paths or ["app/uno.php"]
        request = self.files.create_request(self.task["id"], paths, self.actor)
        self.files.respond(request["id"], "approved", "", self.other)
        self.files.respond(request["id"], "approved", "", self.third)
        self.task = self.move_task_to_por_subir()
        return self.task

    def move_task_to_por_subir(self):
        current = self.store.get_task_by_id(self.task["id"])
        current = self.tasks.update_task("desarrollo", current["id"], {"revision":current["revision"], "status":"EN CURSO"}, self.actor)
        current = self.tasks.update_task("desarrollo", current["id"], {"revision":current["revision"], "status":"EN PRUEBAS"}, self.actor)
        return self.tasks.update_task("desarrollo", current["id"], {"revision":current["revision"], "status":"POR SUBIR"}, {"id":9, "username":"admin", "role":"admin"})

    def test_association_keeps_normalized_path_actor_and_time(self):
        result = self.files.associate(self.task["id"], ["app\\uno.php"], self.actor)
        self.assertEqual((result["files"][0]["path"], result["files"][0]["associated_by"]), ("app/uno.php", "ana"))
        self.assertTrue(result["files"][0]["associated_at"])

    def test_only_admin_configures_night_paths_and_default_is_day(self):
        admin = {"id":9, "username":"admin", "role":"admin"}
        with self.assertRaises(AppError):
            self.files.add_night_upload_path("app/uno.php", self.actor)
        with self.assertRaises(AppError):
            self.files.add_night_upload_path("app", admin)
        rule = self.files.add_night_upload_path("app\\uno.php", admin)
        self.files.add_night_upload_path("app/uno.php", admin)
        self.assertEqual(rule["classification"], "night")
        self.assertEqual(self.files.upload_classification(["app/dos.js"]), "day")
        self.assertEqual(self.files.upload_classification(["app/dos.js", "app/uno.php"]), "night")
        self.assertEqual(len(self.files.upload_rules(admin)), 1)
        self.assertEqual(self.db.audit.count_documents({"action":"file.upload_rule_add"}), 1)
        self.files.remove_night_upload_path("app/uno.php", admin)
        self.assertEqual(self.files.upload_classification(["app/uno.php"]), "day")

    def test_catalog_marks_day_and_night_paths_visually(self):
        admin = {"id":9, "username":"admin", "role":"admin"}
        self.files.add_night_upload_path("app/uno.php", admin)
        children = self.files.catalog_tree()["tree"][0]["children"]
        classes = {item["path"]: item["upload_classification"] for item in children}
        self.assertEqual(classes, {"app/uno.php":"night", "app/dos.js":"day"})

    def test_upload_request_freezes_night_classification_and_sql_details(self):
        admin = {"id":9, "username":"admin", "role":"admin"}
        self.prepare_upload_task(["app/uno.php", "app/dos.js"])
        self.files.add_night_upload_path("app/dos.js", admin)
        created = self.files.create_upload_request(self.task["id"], ["app/uno.php", "app/dos.js"],
            "Ejecutar después de archivos", "UPDATE tabla SET activo=1;",
            {"name":"cambio.sql", "content":"ALTER TABLE tabla ADD campo INT;"}, self.actor)
        self.assertEqual((created["classification"], created["status"]), ("night", "pending"))
        self.db.upload_requests.update_one({"_id":created["id"]}, {"$unset":{"task_name":""}})
        summary = self.files.list_upload_requests()[0]
        self.assertEqual(summary["task_name"], self.task["name"])
        self.assertTrue(summary["has_sql_text"])
        self.assertNotIn("sql_text", summary)
        self.assertNotIn("content", summary["sql_attachment"])
        detail = self.files.get_upload_request(created["id"])
        self.assertEqual(detail["sql_attachment"]["content"], "ALTER TABLE tabla ADD campo INT;")
        self.assertEqual(self.db.audit.count_documents({"action":"upload.request_create"}), 1)

    def test_transfer_command_uses_stored_request_files_and_is_audited(self):
        self.prepare_upload_task(["app/uno.php", "app/dos.js"])
        created = self.files.create_upload_request(self.task["id"], ["app/uno.php", "app/dos.js"],
            "", "", None, self.actor)
        transfer = self.files.generate_transfer_command(created["id"], self.actor)
        self.assertIn('"/var/www/pre/app/uno.php"', transfer["command"])
        self.assertIn('"ubuntu@50.17.233.172:/var/www/html/app"', transfer["command"])
        self.assertEqual(transfer["file_count"], 2)
        self.assertEqual(self.db.audit.count_documents({"action":"upload.transfer_command_generate"}), 1)

    def test_only_admin_confirms_upload_and_task_moves_to_subida_without_releasing_files(self):
        admin = {"id":9, "username":"admin", "role":"admin"}
        self.prepare_upload_task()
        created = self.files.create_upload_request(self.task["id"], ["app/uno.php"], "", "", None, self.actor)
        current = self.store.get_task_by_id(self.task["id"])
        with self.assertRaises(AppError):
            self.tasks.update_task(current["category"], current["id"],
                {"revision":current["revision"], "status":"SUBIDA"}, self.actor)
        with self.assertRaises(AppError):
            self.files.confirm_upload_request(created["id"], self.actor)
        confirmed = self.files.confirm_upload_request(created["id"], admin)
        task = self.store.get_task_by_id(self.task["id"])
        self.assertEqual((confirmed["status"], confirmed["confirmed_by"], task["status"]),
            ("uploaded", "admin", "SUBIDA"))
        self.assertTrue(confirmed["confirmed_at"])
        self.assertFalse(task.get("actual_end"))
        self.assertEqual(self.db.file_claims.find_one({"_id":"app/uno.php"})["state"], "in_use")
        self.assertEqual(self.db.audit.count_documents({"action":"upload.request_confirm"}), 1)
        self.assertEqual(self.db.audit.count_documents({"action":"upload.task_status_changed"}), 1)
        with self.assertRaises(AppError):
            self.files.confirm_upload_request(created["id"], admin)
        finished = self.tasks.update_task(task["category"], task["id"],
            {"revision":task["revision"], "status":"TERMINADO"}, self.actor)
        self.assertEqual(finished["status"], "TERMINADO")
        self.assertIsNone(self.db.file_claims.find_one({"_id":"app/uno.php"}))

    def test_upload_pending_and_history_views_are_separate(self):
        admin = {"id":9, "username":"admin", "role":"admin"}
        self.prepare_upload_task()
        created = self.files.create_upload_request(self.task["id"], ["app/uno.php"], "", "", None, self.actor)
        self.assertEqual([item["id"] for item in self.files.list_upload_requests("pending")], [created["id"]])
        self.assertEqual(self.files.list_upload_requests("history"), [])
        self.files.confirm_upload_request(created["id"], admin)
        self.assertEqual(self.files.list_upload_requests("pending"), [])
        self.assertEqual([item["id"] for item in self.files.list_upload_requests("history")], [created["id"]])

    def test_upload_request_requires_por_subir_occupied_files_and_is_unique(self):
        with self.assertRaises(AppError):
            self.files.create_upload_request(self.task["id"], ["app/uno.php"], "", "", None, self.actor)
        self.prepare_upload_task()
        created = self.files.create_upload_request(self.task["id"], ["app/uno.php"], "", "", None, self.actor)
        self.assertEqual(created["classification"], "day")
        with self.assertRaises(AppError):
            self.files.create_upload_request(self.task["id"], ["app/uno.php"], "", "", None, self.actor)
        with self.assertRaises(AppError):
            self.files.create_upload_request(self.task["id"], ["app/dos.js"], "", "", None, self.actor)

    def test_upload_sql_attachment_validation(self):
        self.prepare_upload_task()
        for attachment in ({"name":"script.txt", "content":"SELECT 1"},
                           {"name":"script.sql", "content":"x" * (512 * 1024 + 1)}):
            with self.subTest(attachment=attachment["name"]), self.assertRaises(AppError):
                self.files.create_upload_request(self.task["id"], ["app/uno.php"], "", "", attachment, self.actor)

    def test_upload_request_http_routes(self):
        self.prepare_upload_task()
        server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(self.tasks, None, None, self.files))
        thread = threading.Thread(target=server.serve_forever, daemon=True);thread.start()
        base = f"http://127.0.0.1:{server.server_port}"
        try:
            with urlopen(base + "/api/config") as response: token = json.load(response)["csrf_token"]
            body = json.dumps({"task_id":self.task["id"], "paths":["app/uno.php"], "comments":"HTTP", "sql_text":"SELECT 1", "sql_attachment":None}).encode()
            with urlopen(Request(base + "/api/upload-requests", body, {"Content-Type":"application/json", "X-CSRF-Token":token}, method="POST")) as response:
                created = json.load(response)["request"]
            with urlopen(base + "/api/upload-requests") as response:
                self.assertEqual(json.load(response)["requests"][0]["id"], created["id"])
            with urlopen(base + "/api/file-uses") as response:
                self.assertEqual(json.load(response)["uses"][0]["task"]["id"], self.task["id"])
            with urlopen(base + f"/api/upload-requests/{created['id']}") as response:
                self.assertEqual(json.load(response)["request"]["sql_text"], "SELECT 1")
            command_body = json.dumps({}).encode()
            command_request = Request(base + f"/api/upload-requests/{created['id']}/transfer-command", command_body,
                {"Content-Type":"application/json", "X-CSRF-Token":token}, method="POST")
            with urlopen(command_request) as response:
                self.assertIn("scp -i", json.load(response)["transfer"]["command"])
            confirm_request = Request(base + f"/api/upload-requests/{created['id']}/confirm", command_body,
                {"Content-Type":"application/json", "X-CSRF-Token":token}, method="POST")
            with urlopen(confirm_request) as response:
                confirmed = json.load(response)["request"]
            self.assertEqual(confirmed["status"], "uploaded")
            self.assertEqual(self.store.get_task_by_id(self.task["id"])["status"], "SUBIDA")
        finally:
            server.shutdown();server.server_close();thread.join()

    def test_all_approvals_occupy_and_completion_releases(self):
        request = self.files.create_request(self.task["id"], ["app/uno.php"], self.actor)
        self.assertEqual(request["status"], "pending")
        self.files.respond(request["id"], "approved", "", self.other)
        approved = self.files.respond(request["id"], "approved", "", self.third)
        self.assertEqual(approved["status"], "approved")
        self.assertEqual(self.db.file_claims.find_one({"_id":"app/uno.php"})["state"], "in_use")
        current = self.move_task_to_por_subir()
        self.tasks.update_task("desarrollo", current["id"], {"revision":current["revision"], "status":"TERMINADO"}, self.actor)
        self.assertIsNone(self.db.file_claims.find_one({"_id":"app/uno.php"}))
        self.assertEqual(self.db.audit.count_documents({"action":"file.release_on_completion"}), 1)

    def test_rejection_releases_pending_claim_and_requires_reason(self):
        request = self.files.create_request(self.task["id"], ["app/uno.php"], self.actor)
        with self.assertRaises(AppError): self.files.respond(request["id"], "rejected", "", self.other)
        rejected = self.files.respond(request["id"], "rejected", "Conflicto local", self.other)
        self.assertEqual(rejected["status"], "rejected")
        self.assertIsNone(self.db.file_claims.find_one({"_id":"app/uno.php"}))

    def test_completion_cancels_pending_requests(self):
        request = self.files.create_request(self.task["id"], ["app/uno.php"], self.actor)
        current = self.move_task_to_por_subir()
        self.tasks.update_task("desarrollo", current["id"], {"revision":current["revision"], "status":"TERMINADO"}, self.actor)
        self.assertEqual(self.files.get_request(request["id"])["status"], "cancelled")
        self.assertIsNone(self.db.file_claims.find_one({"_id":"app/uno.php"}))

    def test_ten_minute_exception_requires_exactly_one_absent(self):
        request = self.files.create_request(self.task["id"], ["app/uno.php"], self.actor)
        old = datetime.now(timezone.utc) - timedelta(minutes=11)
        self.db.file_requests.update_one({"_id":request["id"]}, {"$set":{"created_at":old}})
        self.files.process_due_requests()
        self.assertEqual(self.files.get_request(request["id"])["status"], "pending")
        approved = self.files.respond(request["id"], "approved", "", self.other)
        self.assertEqual((approved["status"], approved["approval_mode"]), ("approved", "exception"))
        self.assertEqual(approved["auto_approval"]["absent_username"], "carla")
        self.assertGreaterEqual(approved["auto_approval"]["elapsed_seconds"], 600)

    def test_incompatible_pending_request_is_rejected_atomically(self):
        self.files.create_request(self.task["id"], ["app/uno.php"], self.actor)
        other_task = self.tasks.create_task(task_payload("Otro", self.other["assignee"]), self.other)
        with self.assertRaises(AppError): self.files.create_request(other_task["id"], ["app/uno.php", "app/dos.js"], self.other)
        self.assertIsNone(self.db.file_claims.find_one({"_id":"app/dos.js"}))

    def test_statistics_distinguish_explicit_and_absent_responses(self):
        request = self.files.create_request(self.task["id"], ["app/uno.php"], self.actor)
        self.db.file_requests.update_one({"_id":request["id"]}, {"$set":{"created_at":datetime.now(timezone.utc)-timedelta(minutes=11)}})
        self.files.respond(request["id"], "approved", "", self.other)
        stats = {item["username"]:item for item in self.files.statistics()}
        self.assertEqual((stats["bruno"]["approved"], stats["carla"]["auto_absent"], stats["carla"]["unanswered"]), (1, 1, 1))

    def test_availability_notifications_follow_responses_and_notify_requester(self):
        request = self.files.create_request(self.task["id"], ["app/uno.php"], self.actor)
        bruno = self.notifications.list_for(self.other)
        self.assertEqual((bruno["unread"], bruno["notifications"][0]["action_status"]), (1, "pending"))
        self.files.respond(request["id"], "approved", "", self.other)
        bruno = self.notifications.list_for(self.other)
        self.assertEqual((bruno["unread"], bruno["notifications"][0]["action_detail"]), (0, "1/2 respuestas"))
        self.files.respond(request["id"], "approved", "", self.third)
        requester = self.notifications.list_for(self.actor)
        self.assertEqual((requester["unread"], requester["notifications"][0]["type"],
            requester["notifications"][0]["action_status"]), (1, "file_availability_approved", "approved"))

    def test_upload_request_notifies_admin_and_confirmation_updates_notification(self):
        admin = {"id":9, "username":"admin", "role":"admin"}
        self.prepare_upload_task()
        self.db.users.insert_one({"_id":9, "username":"admin", "username_key":"admin", "role":"admin", "active":True})
        created = self.files.create_upload_request(self.task["id"], ["app/uno.php"], "", "", None, self.actor)
        pending = self.notifications.list_for(admin)
        self.assertEqual((pending["unread"], pending["notifications"][0]["target_id"]), (1, created["id"]))
        self.files.confirm_upload_request(created["id"], admin)
        confirmed = self.notifications.list_for(admin)
        self.assertEqual((confirmed["unread"], confirmed["notifications"][0]["action_status"]), (0, "uploaded"))

    def test_regular_user_only_requests_for_assigned_tasks_but_admin_can_use_all(self):
        self.assertEqual(len(self.tasks.search_tasks("Desarrollo", self.actor)), 1)
        self.assertEqual(self.tasks.search_tasks("Desarrollo", self.other), [])
        self.assertEqual(len(self.tasks.search_tasks("Desarrollo", {"id":9, "username":"admin", "role":"admin"})), 1)
        with self.assertRaises(AppError) as error:
            self.files.create_request(self.task["id"], ["app/uno.php"], self.other)
        self.assertEqual(error.exception.status, 403)
        admin = {"id":9, "username":"admin", "role":"admin"}
        request = self.files.create_request(self.task["id"], ["app/uno.php"], admin)
        self.assertEqual(request["task_id"], self.task["id"])

    def test_regular_user_cannot_request_upload_for_another_assignee(self):
        self.prepare_upload_task()
        with self.assertRaises(AppError) as error:
            self.files.create_upload_request(self.task["id"], ["app/uno.php"], "", "", None, self.other)
        self.assertEqual(error.exception.status, 403)
        created = self.files.create_upload_request(self.task["id"], ["app/uno.php"], "", "", None, self.actor)
        self.assertEqual(created["task_id"], self.task["id"])

    def test_active_uses_are_filtered_and_can_return_the_task(self):
        self.prepare_upload_task()
        own = self.files.active_uses(self.actor)
        foreign = self.files.active_uses(self.other)
        admin = self.files.active_uses({"id":9, "username":"admin", "role":"admin"})
        self.assertEqual((own[0]["task"]["id"], own[0]["files"][0]["path"]), (self.task["id"], "app/uno.php"))
        self.assertEqual(foreign, [])
        self.assertEqual(admin[0]["task"]["id"], self.task["id"])

    def test_task_activity_groups_requests_uploads_and_active_files(self):
        self.prepare_upload_task()
        upload = self.files.create_upload_request(self.task["id"], ["app/uno.php"], "", "", None, self.actor)
        activity = self.files.task_activity(self.task["id"])
        self.assertEqual(activity["task"]["id"], self.task["id"])
        self.assertEqual(activity["active_files"][0]["path"], "app/uno.php")
        self.assertEqual(activity["availability_requests"][0]["status"], "approved")
        self.assertEqual(activity["upload_requests"][0]["id"], upload["id"])


if __name__ == "__main__": unittest.main()
