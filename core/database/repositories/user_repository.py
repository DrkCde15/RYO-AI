from typing import Optional
from core.database.repository import BaseRepository


class UserRepository(BaseRepository):
    def create(self, username: str, senha_hash: str) -> bool:
        return self.insert("usuarios", {
            "username": username,
            "senha_hash": senha_hash,
        })

    def find_by_username(self, username: str) -> Optional[dict]:
        return self.find_one("usuarios", "username = ?", (username,))

    def update_last_login(self, username: str) -> bool:
        from datetime import datetime
        return self.update("usuarios", {"last_login": datetime.now().isoformat()},
                           "username = ?", (username,))

    def list_all(self) -> list[dict]:
        return self.find_all("usuarios", order="created_at DESC")

    def exists(self, username: str) -> bool:
        return super().exists("usuarios", "username = ?", (username,))


class SessionRepository(BaseRepository):
    def create(self, session_id: str, username: str, token: str, expires_at: str) -> bool:
        return self.insert("sessoes", {
            "id": session_id,
            "username": username,
            "token": token,
            "expires_at": expires_at,
        })

    def find_valid(self, token: str) -> Optional[dict]:
        from datetime import datetime
        return self.find_one(
            "sessoes",
            "token = ? AND is_valid = 1 AND expires_at > ?",
            (token, datetime.now().isoformat()),
        )

    def find_by_username(self, username: str) -> list[dict]:
        return self.find_all("sessoes", "username = ?", (username,), order="created_at DESC")

    def invalidate(self, token: str) -> bool:
        return self.update("sessoes", {"is_valid": 0}, "token = ?", (token,))

    def find_by_session_id(self, session_id: str) -> Optional[dict]:
        return self.find_one("sessoes", "id = ?", (session_id,))


class MessageRepository(BaseRepository):
    def save(self, session_id: str, message: str, msg_type: str) -> bool:
        import uuid
        return self.insert("message_store", {
            "id": str(uuid.uuid4()),
            "session_id": session_id,
            "message": message,
            "type": msg_type,
        })

    def find_by_session(self, session_id: str, limit: int = 50) -> list[dict]:
        return self.find_all("message_store", "session_id = ?", (session_id,),
                             order="timestamp ASC", limit=limit)


class LogRepository(BaseRepository):
    def log(self, username: str, acao: str) -> bool:
        import uuid
        return self.insert("logs", {
            "id": str(uuid.uuid4()),
            "username": username,
            "acao": acao,
        })


class AgentTaskRepository(BaseRepository):
    def create(self, task_id: str, username: str, objective: str, status: str = "pending") -> bool:
        return self.insert("agent_tasks", {
            "id": task_id,
            "username": username,
            "objective": objective,
            "status": status,
        })

    def update_status(self, task_id: str, status: str, result: str = "") -> bool:
        data = {"status": status, "updated_at": __import__("datetime").datetime.now().isoformat()}
        if result:
            data["result"] = result
        return self.update("agent_tasks", data, "id = ?", (task_id,))
