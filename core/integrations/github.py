from __future__ import annotations

import logging
from typing import Any

from core.integrations.base import BaseIntegration, IntegrationConfig

logger = logging.getLogger(__name__)


class GitHubIntegration(BaseIntegration):
    @property
    def name(self) -> str:
        return "github"

    def _client(self):
        from integrations.github.client import GitHubClient
        return GitHubClient(token=self.config.token)

    def health_check(self) -> bool:
        try:
            client = self._client()
            repos = client.list_repos()
            return isinstance(repos, list)
        except Exception as e:
            logger.debug("GitHub health check failed: %s", e)
            return False

    def list_repos(self) -> list[dict[str, Any]]:
        return self._client().list_repos() or []

    def list_commits(self, repo: str, branch: str = "main") -> list[dict[str, Any]]:
        return self._client().list_commits(repo, branch) or []

    def list_pulls(self, repo: str, state: str = "open") -> list[dict[str, Any]]:
        return self._client().list_pull_requests(repo, state) or []

    def get_diff(self, repo: str, pr_number: int) -> str:
        return self._client().get_pr_diff(repo, pr_number) or ""


class GitLabIntegration(BaseIntegration):
    @property
    def name(self) -> str:
        return "gitlab"

    def _client(self):
        from integrations.gitlab.client import GitLabClient
        return GitLabClient(token=self.config.token, url=self.config.url)

    def health_check(self) -> bool:
        try:
            client = self._client()
            projects = client.list_projects()
            return isinstance(projects, list)
        except Exception as e:
            logger.debug("GitLab health check failed: %s", e)
            return False

    def list_projects(self) -> list[dict[str, Any]]:
        return self._client().list_projects() or []

    def list_commits(self, project_id: str, branch: str = "main") -> list[dict[str, Any]]:
        return self._client().list_commits(project_id, branch) or []

    def list_merges(self, project_id: str, state: str = "opened") -> list[dict[str, Any]]:
        return self._client().list_merge_requests(project_id, state) or []
