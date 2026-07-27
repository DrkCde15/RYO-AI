from typing import Optional
from core.database.repository import BaseRepository


class AuditRepository(BaseRepository):
    def log(self, username: str, action: str, resource: str = "",
            resource_id: str = "", details: str = "", ip_address: str = "",
            status: str = "success") -> bool:
        import uuid
        return self.insert("audit_logs", {
            "id": str(uuid.uuid4()),
            "username": username,
            "action": action,
            "resource": resource,
            "resource_id": resource_id,
            "details": details,
            "ip_address": ip_address,
            "status": status,
        })

    def find_by_user(self, username: str, limit: int = 50) -> list[dict]:
        return self.find_all("audit_logs", "username = ?", (username,),
                             order="timestamp DESC", limit=limit)

    def find_all_logs(self, limit: int = 100) -> list[dict]:
        return self.find_all("audit_logs", order="timestamp DESC", limit=limit)

    def clean_old(self, days: int = 90) -> bool:
        from datetime import datetime, timedelta
        cutoff = (datetime.now() - timedelta(days=days)).isoformat()
        return self.delete("audit_logs", "timestamp < ?", (cutoff,))
