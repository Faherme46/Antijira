import json
import threading
import unittest
from http.server import ThreadingHTTPServer
from urllib.request import Request, urlopen

import mongomock

from antijira.domain import AppError
from antijira.mongo_service import MongoTaskService
from antijira.mongodb import MongoStore
from antijira.notifications import NotificationService
from app import make_handler


class NotificationTests(unittest.TestCase):
    def setUp(self):
        self.store = MongoStore(database=mongomock.MongoClient().antijira_notifications)
        self.notifications = NotificationService(self.store)
        self.user = {"id":1, "username":"ana", "role":"user"}
        self.other = {"id":2, "username":"bruno", "role":"user"}

    def test_notifications_are_private_and_marking_read_does_not_delete_them(self):
        self.notifications.create([self.user], "test", "Aviso", "Mensaje", "file_request", 7,
            "DS0001", "pending", "Pendiente")
        result = self.notifications.list_for(self.user)
        self.assertEqual((result["unread"], len(result["notifications"])), (1, 1))
        with self.assertRaises(AppError):
            self.notifications.mark_read(result["notifications"][0]["id"], self.other)
        self.notifications.mark_read(result["notifications"][0]["id"], self.user)
        result = self.notifications.list_for(self.user)
        self.assertEqual((result["unread"], len(result["notifications"])), (0, 1))

    def test_http_list_and_read_all_routes(self):
        test_user = {"id":0, "username":"test", "role":"admin"}
        self.notifications.create([test_user], "test", "Aviso", "Mensaje", "upload_request", 3)
        service = MongoTaskService(self.store)
        server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(service, None, None, None, self.notifications))
        thread = threading.Thread(target=server.serve_forever, daemon=True);thread.start()
        base = f"http://127.0.0.1:{server.server_port}"
        try:
            with urlopen(base + "/api/config") as response: token = json.load(response)["csrf_token"]
            with urlopen(base + "/api/notifications") as response:
                self.assertEqual(json.load(response)["unread"], 1)
            request = Request(base + "/api/notifications/read-all", b"{}",
                {"Content-Type":"application/json", "X-CSRF-Token":token}, method="POST")
            with urlopen(request) as response:
                self.assertEqual(json.load(response)["updated"], 1)
            self.assertEqual(self.notifications.list_for(test_user)["unread"], 0)
        finally:
            server.shutdown();server.server_close();thread.join()


if __name__ == "__main__": unittest.main()
