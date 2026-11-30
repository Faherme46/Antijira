"""Notificaciones internas persistentes para eventos accionables de Antijira."""
from datetime import datetime, timezone

from .domain import AppError


class NotificationService:
    def __init__(self, store):
        self.store = store

    @staticmethod
    def _now():
        return datetime.now(timezone.utc)

    @staticmethod
    def _public(item):
        return {"id": item["_id"], "type": item.get("type"), "title": item.get("title", ""),
            "message": item.get("message", ""), "target_type": item.get("target_type"),
            "target_id": item.get("target_id"), "task_code": item.get("task_code"),
            "action_status": item.get("action_status"), "action_detail": item.get("action_detail", ""),
            "created_at": item["created_at"].isoformat(),
            "read_at": item["read_at"].isoformat() if isinstance(item.get("read_at"), datetime) else item.get("read_at")}

    def create(self, recipients, kind, title, message, target_type, target_id, task_code=None,
               action_status=None, action_detail=""):
        seen, documents = set(), []
        now = self._now()
        for recipient in recipients:
            user_id = recipient.get("id") if isinstance(recipient, dict) else None
            if type(user_id) is not int or user_id in seen:
                continue
            seen.add(user_id)
            documents.append({"_id": self.store._next("notification_id"), "user_id": user_id,
                "username": recipient.get("username"), "type": kind, "title": title,
                "message": message, "target_type": target_type, "target_id": target_id,
                "task_code": task_code, "action_status": action_status,
                "action_detail": action_detail, "created_at": now, "read_at": None})
        if documents:
            self.store.db.notifications.insert_many(documents, ordered=True)
        return len(documents)

    def active_admins(self):
        return [{"id": item["_id"], "username": item["username"]} for item in
            self.store.db.users.find({"active": True, "role": "admin"}, {"username": 1})]

    def list_for(self, actor, limit=50):
        if not actor or type(actor.get("id")) is not int:
            raise AppError("Debes iniciar sesión.", 401)
        limit = min(max(int(limit), 1), 50)
        query = {"user_id": actor["id"]}
        rows = [self._public(item) for item in self.store.db.notifications.find(query).sort("created_at", -1).limit(limit)]
        unread = self.store.db.notifications.count_documents({**query, "read_at": None})
        return {"notifications": rows, "unread": unread}

    def mark_read(self, notification_id, actor):
        if type(notification_id) is not int:
            raise AppError("Referencia de notificación inválida.")
        now = self._now()
        result = self.store.db.notifications.update_one({"_id": notification_id, "user_id": actor.get("id")},
            {"$set": {"read_at": now}})
        if not result.matched_count:
            raise AppError("La notificación no existe.", 404)
        return self._public(self.store.db.notifications.find_one({"_id": notification_id}))

    def mark_all_read(self, actor):
        result = self.store.db.notifications.update_many({"user_id": actor.get("id"), "read_at": None},
            {"$set": {"read_at": self._now()}})
        return {"updated": result.modified_count}

    def mark_target_read(self, user_id, target_type, target_id):
        self.store.db.notifications.update_many({"user_id": user_id, "target_type": target_type,
            "target_id": target_id, "read_at": None}, {"$set": {"read_at": self._now()}})

    def update_target(self, target_type, target_id, status, detail=""):
        self.store.db.notifications.update_many({"target_type": target_type, "target_id": target_id},
            {"$set": {"action_status": status, "action_detail": detail}})
