"""Servidor HTTP nativo. Ejecutar: python app.py"""
import argparse
import json
import logging
import secrets
import getpass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from http.cookies import SimpleCookie
from urllib.parse import urlsplit, unquote
from antijira.domain import AppError, ROOT, parameters, duration_days, valid_date
from antijira.calendar_co import business_end
from antijira.locking import InstanceLock
from antijira.mongo_service import MongoTaskService
from antijira.mongodb import MongoStore
from antijira.auth import AuthService
from antijira.project_service import ProjectService
from antijira.file_catalog import ExternalFileCatalog
from antijira.file_availability import FileAvailabilityService
from antijira.notifications import NotificationService

ASSETS = {"/": ("templates/index.html", "text/html; charset=utf-8"),
          "/static/app.js": ("static/app.js", "text/javascript; charset=utf-8"),
          "/static/auth.js": ("static/auth.js", "text/javascript; charset=utf-8"),
          "/static/table.js": ("static/table.js", "text/javascript; charset=utf-8"),
          "/static/projects.js": ("static/projects.js", "text/javascript; charset=utf-8"),
          "/static/quality.js": ("static/quality.js", "text/javascript; charset=utf-8"),
          "/static/files.js": ("static/files.js", "text/javascript; charset=utf-8"),
          "/static/notifications.js": ("static/notifications.js", "text/javascript; charset=utf-8"),
          "/static/auth.css": ("static/auth.css", "text/css; charset=utf-8"),
          "/static/notifications.css": ("static/notifications.css", "text/css; charset=utf-8"),
          "/static/table.css": ("static/table.css", "text/css; charset=utf-8"),
          "/static/projects.css": ("static/projects.css", "text/css; charset=utf-8"),
          "/static/quality.css": ("static/quality.css", "text/css; charset=utf-8"),
          "/static/files.css": ("static/files.css", "text/css; charset=utf-8"),
          "/static/styles-v2.css": ("static/styles-v2.css", "text/css; charset=utf-8"),
          "/static/styles.css": ("static/styles.css", "text/css; charset=utf-8")}


def make_handler(service, auth_service=None, project_service=None, file_service=None, notification_service=None):
    csrf_token = secrets.token_urlsafe(32)

    class Handler(BaseHTTPRequestHandler):
        server_version = "Antijira/1.0"

        def reply(self, status, body, content_type="application/json; charset=utf-8", cookies=None):
            data = json.dumps(body, ensure_ascii=False).encode("utf-8") if isinstance(body, (dict, list)) else body
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
            for cookie in cookies or []:
                self.send_header("Set-Cookie", cookie)
            self.end_headers()
            self.wfile.write(data)

        def session_token(self):
            cookie = SimpleCookie()
            try:
                cookie.load(self.headers.get("Cookie", ""))
                return cookie["antijira_session"].value if "antijira_session" in cookie else ""
            except Exception:
                return ""

        def current_user(self):
            if auth_service is None:
                return {"id": 0, "username": "test", "role": "admin", "active": True, "permanent": True}
            return auth_service.authenticate(self.session_token())

        def require_user(self, admin=False):
            user = self.current_user()
            if not user:
                raise AppError("Debes iniciar sesión.", 401)
            if admin and user.get("role") != "admin":
                raise AppError("Se requieren permisos de administrador.", 403)
            return user

        def read_json_body(self):
            if self.headers.get("Content-Type", "").split(";")[0] != "application/json":
                raise AppError("El contenido debe enviarse como application/json.", 415)
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                raise AppError("Tamaño del mensaje inválido.")
            if not 0 < length <= 131072:
                raise AppError("La solicitud está vacía o excede el tamaño permitido.", 413)
            try:
                payload = json.loads(self.rfile.read(length))
            except (ValueError, UnicodeDecodeError):
                raise AppError("El cuerpo JSON no es válido.")
            if not isinstance(payload, dict):
                raise AppError("Envía un objeto JSON.")
            return payload

        def do_GET(self):
            try:
                parsed_url = urlsplit(self.path)
                path = parsed_url.path
                if path in ASSETS:
                    name, mime = ASSETS[path]
                    return self.reply(200, (ROOT / name).read_bytes(), mime)
                if path == "/api/session":
                    user = self.current_user()
                    return self.reply(200, {"authenticated": bool(user), "user": user})
                if path == "/api/config":
                    self.require_user()
                    return self.reply(200, {"parameters": service.public_config(), "csrf_token": csrf_token})
                if path == "/api/tasks":
                    self.require_user()
                    return self.reply(200, service.list_tasks())
                parts = path.strip("/").split("/")
                if path == "/api/tasks/search":
                    user = self.require_user()
                    from urllib.parse import parse_qs
                    return self.reply(200, {"tasks": service.search_tasks(parse_qs(parsed_url.query).get("q", [""])[0], user)})
                if path == "/api/file-uses" and file_service:
                    return self.reply(200, {"uses": file_service.active_uses(self.require_user())})
                if path == "/api/files/catalog" and file_service:
                    self.require_user()
                    from urllib.parse import parse_qs
                    force = parse_qs(parsed_url.query).get("refresh", ["0"])[0] == "1"
                    return self.reply(200, file_service.catalog_tree(force))
                if path == "/api/file-requests" and file_service:
                    return self.reply(200, file_service.list_requests(self.require_user()))
                if path == "/api/file-stats" and file_service:
                    self.require_user()
                    return self.reply(200, {"users": file_service.statistics()})
                if path == "/api/notifications" and notification_service:
                    return self.reply(200, notification_service.list_for(self.require_user()))
                if path == "/api/file-upload-rules" and file_service:
                    user = self.require_user(admin=True)
                    return self.reply(200, {"rules": file_service.upload_rules(user)})
                if path == "/api/upload-requests" and file_service:
                    self.require_user()
                    from urllib.parse import parse_qs
                    view = parse_qs(parsed_url.query).get("view", ["pending"])[0]
                    if view not in {"pending", "history"}:
                        raise AppError("Vista de solicitudes de subida inválida.")
                    return self.reply(200, {"requests": file_service.list_upload_requests(view)})
                if file_service and len(parts) == 3 and parts[:2] == ["api", "upload-requests"] and parts[2].isdigit():
                    self.require_user()
                    return self.reply(200, {"request": file_service.get_upload_request(int(parts[2]))})
                if path == "/api/task-files" and file_service:
                    self.require_user()
                    from urllib.parse import parse_qs
                    value = parse_qs(parsed_url.query).get("task_id", [""])[0]
                    if not value.isdigit(): raise AppError("Referencia de tarea inválida.")
                    return self.reply(200, file_service.associations(int(value)))
                if path == "/api/task-file-activity" and file_service:
                    self.require_user()
                    from urllib.parse import parse_qs
                    value = parse_qs(parsed_url.query).get("task_id", [""])[0]
                    if not value.isdigit(): raise AppError("Referencia de tarea inválida.")
                    return self.reply(200, file_service.task_activity(int(value)))
                if path == "/api/developments/search":
                    self.require_user()
                    from urllib.parse import parse_qs
                    query = parse_qs(parsed_url.query)
                    project_value = query.get("project_id", [None])[0]
                    if project_value is not None and not project_value.isdigit():
                        raise AppError("Referencia de proyecto inválida.")
                    project_id = int(project_value) if project_value is not None else None
                    return self.reply(200, {"developments": service.search_developments(query.get("q", [""])[0], project_id)})
                if path == "/api/quality-stats":
                    self.require_user()
                    return self.reply(200, service.quality_statistics())
                if len(parts) == 5 and parts[:2] == ["api", "tasks"] and parts[4] == "relations" and parts[3].isdigit():
                    self.require_user()
                    return self.reply(200, service.task_relations(parts[2], int(parts[3])))
                if path == "/api/projects" and project_service:
                    self.require_user()
                    return self.reply(200, {"projects": project_service.list_projects()})
                if path == "/api/projects/search" and project_service:
                    self.require_user()
                    from urllib.parse import parse_qs
                    query = parse_qs(parsed_url.query)
                    return self.reply(200, {"projects": project_service.search(query.get("q", [""])[0], query.get("assignee", [None])[0])})
                if project_service and len(parts) == 3 and parts[:2] == ["api", "projects"] and parts[2].isdigit():
                    self.require_user()
                    return self.reply(200, {"project": project_service.get_project(int(parts[2]))})
                if project_service and len(parts) == 4 and parts[:2] == ["api", "projects"] and parts[2].isdigit() and parts[3] == "tasks":
                    self.require_user()
                    return self.reply(200, project_service.list_tasks(int(parts[2])))
                if project_service and len(parts) == 4 and parts[:2] == ["api", "projects"] and parts[2].isdigit() and parts[3] == "candidates":
                    self.require_user()
                    from urllib.parse import parse_qs
                    query = parse_qs(parsed_url.query).get("q", [""])[0]
                    return self.reply(200, {"tasks": project_service.candidates(int(parts[2]), query)})
                if path == "/api/users":
                    user = self.require_user(admin=True)
                    return self.reply(200, {"users": auth_service.list_users(user)})
                if path == "/api/audit":
                    user = self.require_user(admin=True)
                    return self.reply(200, {"audit": auth_service.list_audit(user)})
                self.reply(404, {"error": "Recurso no encontrado."})
            except AppError as exc:
                self.reply(exc.status, {"error": str(exc)})
            except Exception:
                logging.exception("Error al consultar")
                self.reply(500, {"error": "Error interno del servidor. Consulta el registro de Python."})

        def do_POST(self):
            try:
                path = unquote(urlsplit(self.path).path)
                parts = path.strip("/").split("/")
                if path == "/api/login":
                    if auth_service is None:
                        return self.reply(200, {"user": self.current_user()})
                    payload = self.read_json_body()
                    token, user = auth_service.login(payload.get("username", ""), payload.get("password", ""), self.client_address[0])
                    cookie = f"antijira_session={token}; Path=/; HttpOnly; SameSite=Strict; Max-Age=43200"
                    return self.reply(200, {"user": user}, cookies=[cookie])
                if path == "/api/logout":
                    user = self.require_user()
                    if not secrets.compare_digest(self.headers.get("X-CSRF-Token", ""), csrf_token):
                        raise AppError("Sesión de página vencida. Recarga la página.", 403)
                    if auth_service:
                        auth_service.logout(self.session_token(), user)
                    return self.reply(200, {"ok": True}, cookies=["antijira_session=; Path=/; HttpOnly; SameSite=Strict; Max-Age=0"])
                if path == "/api/users":
                    user = self.require_user(admin=True)
                    if not secrets.compare_digest(self.headers.get("X-CSRF-Token", ""), csrf_token):
                        raise AppError("Sesión de página vencida. Recarga la página.", 403)
                    payload = self.read_json_body()
                    return self.reply(201, {"user": auth_service.create_user(payload, user)})
                if auth_service and self.command == "PUT" and len(parts) == 3 and parts[:2] == ["api", "users"] and parts[2].isdigit():
                    user = self.require_user(admin=True)
                    if not secrets.compare_digest(self.headers.get("X-CSRF-Token", ""), csrf_token):
                        raise AppError("Sesión de página vencida. Recarga la página.", 403)
                    payload = self.read_json_body()
                    return self.reply(200, {"user": auth_service.update_user_assignee(int(parts[2]), payload.get("assignee"), user)})
                if file_service and path in ("/api/files/associate", "/api/file-requests"):
                    user = self.require_user()
                    if not secrets.compare_digest(self.headers.get("X-CSRF-Token", ""), csrf_token):
                        raise AppError("Sesión de página vencida. Recarga la página.", 403)
                    payload = self.read_json_body()
                    if path == "/api/files/associate":
                        return self.reply(200, file_service.associate(payload.get("task_id"), payload.get("paths"), user))
                    return self.reply(201, {"request": file_service.create_request(payload.get("task_id"), payload.get("paths"), user)})
                if file_service and path == "/api/file-upload-rules":
                    user = self.require_user(admin=True)
                    if not secrets.compare_digest(self.headers.get("X-CSRF-Token", ""), csrf_token):
                        raise AppError("Sesión de página vencida. Recarga la página.", 403)
                    payload = self.read_json_body()
                    return self.reply(201, {"rule": file_service.add_night_upload_path(payload.get("path"), user)})
                if file_service and path == "/api/upload-requests":
                    user = self.require_user()
                    if not secrets.compare_digest(self.headers.get("X-CSRF-Token", ""), csrf_token):
                        raise AppError("Sesión de página vencida. Recarga la página.", 403)
                    payload = self.read_json_body()
                    request = file_service.create_upload_request(payload.get("task_id"), payload.get("paths"),
                        payload.get("comments", ""), payload.get("sql_text", ""), payload.get("sql_attachment"), user)
                    return self.reply(201, {"request": request})
                if file_service and len(parts) == 4 and parts[:2] == ["api", "upload-requests"] and parts[2].isdigit() and parts[3] == "transfer-command":
                    user = self.require_user()
                    if not secrets.compare_digest(self.headers.get("X-CSRF-Token", ""), csrf_token):
                        raise AppError("Sesión de página vencida. Recarga la página.", 403)
                    self.read_json_body()
                    return self.reply(200, {"transfer": file_service.generate_transfer_command(int(parts[2]), user)})
                if file_service and len(parts) == 4 and parts[:2] == ["api", "upload-requests"] and parts[2].isdigit() and parts[3] == "confirm":
                    user = self.require_user(admin=True)
                    if not secrets.compare_digest(self.headers.get("X-CSRF-Token", ""), csrf_token):
                        raise AppError("Sesión de página vencida. Recarga la página.", 403)
                    self.read_json_body()
                    return self.reply(200, {"request": file_service.confirm_upload_request(int(parts[2]), user)})
                if file_service and len(parts) == 4 and parts[:2] == ["api", "file-requests"] and parts[2].isdigit() and parts[3] == "respond":
                    user = self.require_user()
                    if not secrets.compare_digest(self.headers.get("X-CSRF-Token", ""), csrf_token):
                        raise AppError("Sesión de página vencida. Recarga la página.", 403)
                    payload = self.read_json_body()
                    return self.reply(200, {"request": file_service.respond(int(parts[2]), payload.get("decision"), payload.get("reason", ""), user)})
                if notification_service and len(parts) == 4 and parts[:2] == ["api", "notifications"] and parts[3] == "read" and parts[2].isdigit():
                    user = self.require_user()
                    if not secrets.compare_digest(self.headers.get("X-CSRF-Token", ""), csrf_token):
                        raise AppError("Sesión de página vencida. Recarga la página.", 403)
                    self.read_json_body()
                    return self.reply(200, {"notification": notification_service.mark_read(int(parts[2]), user)})
                if notification_service and path == "/api/notifications/read-all":
                    user = self.require_user()
                    if not secrets.compare_digest(self.headers.get("X-CSRF-Token", ""), csrf_token):
                        raise AppError("Sesión de página vencida. Recarga la página.", 403)
                    self.read_json_body()
                    return self.reply(200, notification_service.mark_all_read(user))
                project_route = project_service and len(parts) >= 2 and parts[:2] == ["api", "projects"]
                if project_route:
                    user = self.require_user()
                    if not secrets.compare_digest(self.headers.get("X-CSRF-Token", ""), csrf_token):
                        raise AppError("Sesión de página vencida. Recarga la página.", 403)
                    payload = self.read_json_body()
                    if self.command == "POST" and len(parts) == 2:
                        return self.reply(201, {"project": project_service.create_project(payload, user)})
                    if len(parts) < 3 or not parts[2].isdigit():
                        raise AppError("Referencia de proyecto inválida.", 404)
                    project_id = int(parts[2])
                    if self.command == "PUT" and len(parts) == 3:
                        return self.reply(200, {"project": project_service.update_project(project_id, payload, user)})
                    if self.command == "POST" and len(parts) == 4 and parts[3] == "tasks":
                        if "task_id" in payload:
                            if type(payload["task_id"]) is not int:
                                raise AppError("Referencia de tarea inválida.")
                            return self.reply(200, {"task": project_service.link_task(project_id, payload["task_id"], user)})
                        return self.reply(201, {"task": project_service.create_task(project_id, payload, user)})
                    return self.reply(404, {"error": "Recurso no encontrado."})
                editing = self.command == "PUT" and len(parts) == 4 and parts[:2] == ["api", "tasks"]
                if not editing and (self.command != "POST" or path not in ("/api/tasks", "/api/schedule")):
                    return self.reply(404, {"error": "Recurso no encontrado."})
                user = self.require_user()
                if not secrets.compare_digest(self.headers.get("X-CSRF-Token", ""), csrf_token):
                    raise AppError("Sesión de página vencida. Recarga la página.", 403)
                payload = self.read_json_body()
                if path == "/api/schedule":
                    start = valid_date(payload.get("planned_start"), "planned_start")
                    days = duration_days(payload.get("estimated_days"))
                    saturdays = False
                    if type(saturdays) is not bool:
                        raise AppError("La opción de sábados debe ser sí/no.")
                    return self.reply(200, {"planned_end": business_end(start, days, saturdays)})
                if editing:
                    if not parts[3].isdigit() or int(parts[3]) < 2:
                        raise AppError("Referencia de tarea inválida.")
                    task = service.update_task(parts[2], int(parts[3]), payload, user) if auth_service else service.update_task(parts[2], int(parts[3]), payload)
                    return self.reply(200, {"task": task})
                task = service.create_task(payload, user) if auth_service else service.create_task(payload)
                self.reply(201, {"task": task})
            except AppError as exc:
                self.reply(exc.status, {"error": str(exc)})
            except Exception as e:
                logging.exception("Error al registrar")
                self.reply(500, {"error": "No se pudo confirmar el registro. Actualiza el tablero antes de reintentar." + str(e)})

        def do_PUT(self):
            self.do_POST()

        def do_DELETE(self):
            try:
                path = unquote(urlsplit(self.path).path)
                parts = path.strip("/").split("/")
                if file_service and path == "/api/file-upload-rules":
                    user = self.require_user(admin=True)
                    if not secrets.compare_digest(self.headers.get("X-CSRF-Token", ""), csrf_token):
                        raise AppError("Sesión de página vencida. Recarga la página.", 403)
                    payload = self.read_json_body()
                    return self.reply(200, {"rule": file_service.remove_night_upload_path(payload.get("path"), user)})
                if not project_service or len(parts) != 5 or parts[:2] != ["api", "projects"] or parts[3] != "tasks" or not parts[2].isdigit() or not parts[4].isdigit():
                    return self.reply(404, {"error": "Recurso no encontrado."})
                user = self.require_user()
                if not secrets.compare_digest(self.headers.get("X-CSRF-Token", ""), csrf_token):
                    raise AppError("Sesión de página vencida. Recarga la página.", 403)
                task = project_service.unlink_task(int(parts[2]), int(parts[4]), user)
                self.reply(200, {"task": task})
            except AppError as exc:
                self.reply(exc.status, {"error": str(exc)})
            except Exception:
                logging.exception("Error al desvincular")
                self.reply(500, {"error": "No se pudo desvincular la tarea."})

        def setup(self):
            super().setup()
            self.connection.settimeout(60)

    return Handler


def main():
    parser = argparse.ArgumentParser(description="Antijira · gestión de tareas")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=10000)
    parser.add_argument("--init-db", action="store_true", help="Comprobar MongoDB y crear índices y contadores")
    parser.add_argument("--init-admin", action="store_true", help="Crear una sola vez el administrador permanente")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    try:
        with InstanceLock():
            store = MongoStore()
            if args.init_db:
                store.initialize()
                store.close()
                print("MongoDB preparado. Ya puedes ejecutar python app.py.")
                return
            auth = AuthService(store)
            if args.init_admin:
                password = getpass.getpass("Contraseña inicial del administrador (mínimo  caracteres): ")
                confirm = getpass.getpass("Repite la contraseña: ")
                if password != confirm:
                    raise AppError("Las contraseñas no coinciden.")
                user = auth.ensure_admin(password)
                store.close()
                print(f"Administrador permanente creado: {user['username']}")
                return
            try:
                task_service = MongoTaskService(store)
                projects = ProjectService(store, task_service)
                notifications = NotificationService(store)
                files = FileAvailabilityService(store, ExternalFileCatalog(), parameters, notifications=notifications)
                files.task_service = task_service
                task_service.file_service = files
                with ThreadingHTTPServer((args.host, args.port), make_handler(task_service, auth, projects, files, notifications)) as server:
                    print(f"Antijira disponible en http://{args.host}:{args.port}", flush=True)
                    server.serve_forever()
            finally:
                store.close()
    except (AppError, OSError) as exc:
        parser.exit(1, f"No se pudo iniciar Antijira: {exc}\n")
    except KeyboardInterrupt:
        print("\nServidor detenido.")


if __name__ == "__main__":
    main()
