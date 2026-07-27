from typing import Optional
from core.database.repository import BaseRepository


class RoleRepository(BaseRepository):
    def create(self, name: str, description: str = "") -> dict:
        import uuid
        role_id = str(uuid.uuid4())
        self.insert("roles", {"id": role_id, "name": name, "description": description})
        return {"id": role_id, "name": name, "description": description}

    def find_by_name(self, name: str) -> Optional[dict]:
        return self.find_one("roles", "name = ?", (name,))

    def list_all(self) -> list[dict]:
        return self.find_all("roles", order="name ASC")

    def delete(self, role_id: str) -> bool:
        return super().delete("roles", "id = ?", (role_id,))


class PermissionRepository(BaseRepository):
    def create(self, resource: str, action: str, description: str = "") -> dict:
        import uuid
        perm_id = str(uuid.uuid4())
        self.insert("permissions", {
            "id": perm_id, "resource": resource,
            "action": action, "description": description,
        })
        return {"id": perm_id, "resource": resource, "action": action}

    def list_all(self) -> list[dict]:
        return self.find_all("permissions", order="resource, action")

    def find(self, resource: str, action: str) -> Optional[dict]:
        return self.find_one("permissions", "resource = ? AND action = ?", (resource, action))


class UserRoleRepository(BaseRepository):
    def assign(self, username: str, role_id: str, granted_by: str = "system") -> bool:
        return self.insert("user_roles", {
            "username": username,
            "role_id": role_id,
            "granted_by": granted_by,
        })

    def find_by_username(self, username: str) -> list[dict]:
        return self.raw_query(
            """SELECT r.id, r.name, r.description
               FROM user_roles ur
               JOIN roles r ON r.id = ur.role_id
               WHERE ur.username = ?""",
            (username,), fetch=True,
        )

    def has_permission(self, username: str, resource: str, action: str) -> bool:
        result = self.raw_query(
            """SELECT 1 FROM user_roles ur
               JOIN role_permissions rp ON rp.role_id = ur.role_id
               JOIN permissions p ON p.id = rp.permission_id
               WHERE ur.username = ? AND p.resource = ? AND p.action = ?""",
            (username, resource, action), fetchone=True,
        )
        return result is not None

    def user_permissions(self, username: str) -> list[dict]:
        return self.raw_query(
            """SELECT DISTINCT p.resource, p.action
               FROM user_roles ur
               JOIN role_permissions rp ON rp.role_id = ur.role_id
               JOIN permissions p ON p.id = rp.permission_id
               WHERE ur.username = ?""",
            (username,), fetch=True,
        )
