from typing import Optional
from core.database.repository import BaseRepository


class DocumentRepository(BaseRepository):
    def create(self, doc_id: str, filename: str, original_name: str, file_type: str,
               file_size: int, username: str, department: str = "") -> bool:
        return self.insert("documents", {
            "id": doc_id,
            "filename": filename,
            "original_name": original_name,
            "file_type": file_type,
            "file_size": file_size,
            "username": username,
            "department": department,
        })

    def find_by_id(self, doc_id: str) -> Optional[dict]:
        return self.find_one("documents", "id = ?", (doc_id,))

    def find_by_user(self, username: str, limit: int = 50) -> list[dict]:
        return self.find_all("documents", "username = ?", (username,),
                             order="uploaded_at DESC", limit=limit)

    def find_by_department(self, department: str, limit: int = 50) -> list[dict]:
        return self.find_all("documents", "department = ?", (department,),
                             order="uploaded_at DESC", limit=limit)

    def delete(self, doc_id: str) -> bool:
        return super().delete("documents", "id = ?", (doc_id,))


class DocumentChunkRepository(BaseRepository):
    def create(self, chunk_id: str, document_id: str, chunk_index: int, content: str) -> bool:
        return self.insert("document_chunks", {
            "id": chunk_id,
            "document_id": document_id,
            "chunk_index": chunk_index,
            "content": content,
        })

    def find_by_document(self, document_id: str) -> list[dict]:
        return self.find_all("document_chunks", "document_id = ?", (document_id,),
                             order="chunk_index ASC")

    def delete_by_document(self, document_id: str) -> bool:
        return self.delete("document_chunks", "document_id = ?", (document_id,))


class CodeAnalysisRepository(BaseRepository):
    def save(self, analysis_id: str, username: str, filename: str, file_path: str,
             language: str, lines: int, analysis: str) -> bool:
        return self.insert("code_analysis", {
            "id": analysis_id,
            "username": username,
            "filename": filename,
            "file_path": file_path,
            "language": language,
            "lines": lines,
            "analysis": analysis,
        })

    def find_by_user(self, username: str, limit: int = 20) -> list[dict]:
        return self.find_all("code_analysis", "username = ?", (username,),
                             order="created_at DESC", limit=limit)

    def find_by_id(self, analysis_id: str):
        return self.find_one("code_analysis", "id = ?", (analysis_id,))


class IntegrationRepository(BaseRepository):
    def save(self, integration_id: str, username: str, service: str,
             token_secret: str, url: str = "") -> bool:
        return self.insert("integrations", {
            "id": integration_id,
            "username": username,
            "service": service,
            "token_secret": token_secret,
            "url": url,
        })

    def find_active(self, username: str, service: str) -> Optional[dict]:
        return self.find_one(
            "integrations",
            "username = ? AND service = ? AND is_active = 1",
            (username, service),
        )

    def upsert(self, username: str, service: str, token_secret: str, url: str = "") -> bool:
        existing = self.find_active(username, service)
        if existing:
            return self.update("integrations",
                               {"token_secret": token_secret, "url": url},
                               "username = ? AND service = ?",
                               (username, service))
        import uuid
        return self.save(str(uuid.uuid4()), username, service, token_secret, url)
