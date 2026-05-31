"""
GitHub API client for fetching PR data.

Supports both GitHub REST API and fallback to local git operations.
Handles authentication, pagination, and rate limiting gracefully.
"""

import re
import time
from dataclasses import dataclass, field
from typing import Optional
from urllib.parse import urlparse

import requests


@dataclass
class PRInfo:
    """Structured PR metadata."""

    owner: str
    repo: str
    number: int
    title: str
    description: str
    author: str
    base_branch: str
    head_branch: str
    state: str
    url: str
    additions: int
    deletions: int
    changed_files: int
    created_at: str
    updated_at: str
    labels: list[str] = field(default_factory=list)


@dataclass
class FileDiff:
    """A single file's diff information."""

    filename: str
    status: str  # added, modified, removed, renamed, etc.
    additions: int
    deletions: int
    patch: Optional[str] = None
    previous_filename: Optional[str] = None


class GitHubClient:
    """Client for interacting with GitHub REST API to fetch PR data."""

    API_BASE = "https://api.github.com"

    def __init__(self, token: str, verbose: bool = False):
        self.token = token
        self.verbose = verbose
        self.session = requests.Session()
        self.session.headers.update({
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github.v3+json",
            "User-Agent": "ai-code-reviewer/1.0",
        })

    # ------------------------------------------------------------------
    # PR URL parsing
    # ------------------------------------------------------------------

    @staticmethod
    def parse_pr_url(url: str) -> tuple[str, str, int]:
        """Parse a GitHub PR URL into (owner, repo, pr_number).

        Supports formats:
        - https://github.com/owner/repo/pull/123
        - https://github.com/owner/repo/pull/123/files
        - owner/repo#123
        - owner/repo/pull/123
        """
        # Full URL format
        url_match = re.match(
            r"https?://github\.com/([^/]+)/([^/]+)/pull/(\d+)",
            url.rstrip("/").rstrip("/files").rstrip("/commits"),
        )
        if url_match:
            return url_match.group(1), url_match.group(2), int(url_match.group(3))

        # Short format: owner/repo#123
        short_match = re.match(r"([^/]+)/([^#]+)#(\d+)", url)
        if short_match:
            return short_match.group(1), short_match.group(2), int(short_match.group(3))

        # Short format: owner/repo/pull/123
        short_match = re.match(r"([^/]+)/([^/]+)/pull/(\d+)", url)
        if short_match:
            return short_match.group(1), short_match.group(2), int(short_match.group(3))

        raise ValueError(
            f"Cannot parse PR URL: {url}\n"
            f"Expected formats:\n"
            f"  - https://github.com/owner/repo/pull/123\n"
            f"  - owner/repo#123\n"
            f"  - owner/repo/pull/123"
        )

    # ------------------------------------------------------------------
    # API methods
    # ------------------------------------------------------------------

    def _get(self, endpoint: str, params: dict | None = None) -> dict | list:
        """Make a GET request to the GitHub API with rate-limit handling."""
        url = f"{self.API_BASE}{endpoint}"
        if self.verbose:
            print(f"  → GET {endpoint}")

        response = self.session.get(url, params=params or {})
        self._check_response(response)
        return response.json()

    def _get_text(self, endpoint: str) -> str:
        """Make a GET request and return raw text (for diffs)."""
        url = f"{self.API_BASE}{endpoint}"
        if self.verbose:
            print(f"  → GET {endpoint} (text)")

        response = self.session.get(url, headers={
            **self.session.headers,
            "Accept": "application/vnd.github.v3.diff",
        })
        self._check_response(response)
        return response.text

    @staticmethod
    def _check_response(response: requests.Response) -> None:
        """Check for API errors and rate limits."""
        if response.status_code == 200:
            return

        if response.status_code == 401:
            raise PermissionError(
                "GitHub authentication failed. Check your GITHUB_TOKEN.\n"
                "Create one at https://github.com/settings/tokens\n"
                "Required scopes: 'repo' (private) or 'public_repo' (public)."
            )
        elif response.status_code == 403:
            reset_time = int(response.headers.get("X-RateLimit-Reset", 0))
            if reset_time:
                wait = max(0, reset_time - int(time.time()))
                raise RuntimeError(
                    f"GitHub API rate limit exceeded. Resets in ~{wait}s.\n"
                    f"Set GITHUB_TOKEN to increase rate limits."
                )
            raise RuntimeError("GitHub API access forbidden (status 403).")
        elif response.status_code == 404:
            raise RuntimeError(
                "PR not found. Check the URL and ensure you have access to the repo."
            )
        else:
            raise RuntimeError(
                f"GitHub API error: {response.status_code}\n{response.text[:500]}"
            )

    # ------------------------------------------------------------------
    # PR data fetching
    # ------------------------------------------------------------------

    def get_pr_info(self, owner: str, repo: str, pr_number: int) -> PRInfo:
        """Fetch PR metadata."""
        endpoint = f"/repos/{owner}/{repo}/pulls/{pr_number}"
        data = self._get(endpoint)

        description = (data.get("body") or "").strip()
        # Truncate very long descriptions
        if len(description) > 2000:
            description = description[:1997] + "..."

        labels = [label["name"] for label in data.get("labels", [])]

        return PRInfo(
            owner=owner,
            repo=repo,
            number=pr_number,
            title=data["title"],
            description=description,
            author=data["user"]["login"],
            base_branch=data["base"]["ref"],
            head_branch=data["head"]["ref"],
            state=data["state"],
            url=data["html_url"],
            additions=data["additions"],
            deletions=data["deletions"],
            changed_files=data["changed_files"],
            created_at=data["created_at"],
            updated_at=data["updated_at"],
            labels=labels,
        )

    def get_pr_files(self, owner: str, repo: str, pr_number: int) -> list[FileDiff]:
        """Fetch list of files changed in the PR (max 300, paginated)."""
        files = []
        page = 1

        while True:
            endpoint = f"/repos/{owner}/{repo}/pulls/{pr_number}/files"
            data = self._get(endpoint, params={"page": page, "per_page": 100})

            if not data:
                break

            for fdata in data:
                files.append(FileDiff(
                    filename=fdata["filename"],
                    status=fdata["status"],
                    additions=fdata["additions"],
                    deletions=fdata["deletions"],
                    patch=fdata.get("patch"),
                    previous_filename=fdata.get("previous_filename"),
                ))

            if len(data) < 100:
                break
            page += 1

        return files

    def get_pr_diff(self, owner: str, repo: str, pr_number: int) -> str:
        """Fetch the raw unified diff for the entire PR."""
        endpoint = f"/repos/{owner}/{repo}/pulls/{pr_number}"
        return self._get_text(endpoint)

    def get_file_content(
        self, owner: str, repo: str, path: str, ref: str
    ) -> Optional[str]:
        """Fetch file content at a specific ref (for context)."""
        import base64

        try:
            endpoint = f"/repos/{owner}/{repo}/contents/{path}"
            data = self._get(endpoint, params={"ref": ref})
            if isinstance(data, dict) and "content" in data:
                return base64.b64decode(data["content"]).decode("utf-8", errors="replace")
        except Exception:
            pass
        return None
