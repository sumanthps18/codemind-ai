"""GitHub REST integration. Credentials are scoped to api.github.com requests."""

import re
from urllib.parse import quote, urlsplit

import httpx

from app.config import settings

API = "https://api.github.com/repos/"
URL = re.compile(
    r"https://github\.com/([A-Za-z0-9][A-Za-z0-9-]{0,38})/([A-Za-z0-9_.-]{1,104})/?",
    re.IGNORECASE | re.ASCII,
)


class GitHubError(ValueError):
    """Messages safe to send to a user, without upstream URLs or credentials."""


def parse_url(url: str) -> str:
    match = URL.fullmatch(url.strip())
    if match:
        owner, repo = match.groups()
        repo = repo.removesuffix(".git")
        if repo.strip(".") and len(repo) <= 100:
            return f"{owner}/{repo}"
    raise GitHubError("Enter a GitHub repository URL such as https://github.com/owner/project.")


def _headers(token):
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def _check(response):
    if response.status_code == 200:
        return
    if response.status_code in (401, 404):
        raise GitHubError("Repository or branch unavailable. Check the URL and GitHub access.")
    if response.status_code in (403, 429):
        raise GitHubError(
            "GitHub denied access or rate-limited this request. Check access or retry later."
        )
    raise GitHubError("Could not retrieve the GitHub repository.")


def _json(route: str, token):
    try:
        response = httpx.get(API + route, headers=_headers(token), timeout=15)
        _check(response)
        return response.json()
    except GitHubError:
        raise
    except (httpx.HTTPError, ValueError):
        raise GitHubError("Could not reach GitHub or read its response.") from None


def preview(url: str, token: str | None) -> dict:
    slug = parse_url(url)
    repo = _json(slug, token)
    records = _json(slug + "/branches?per_page=100", token)
    if not records:
        raise GitHubError("This repository has no branches to index.")
    default = repo["default_branch"]
    names = [branch["name"] for branch in records]
    return {
        "url": "https://github.com/" + slug,
        "owner": repo["owner"]["login"],
        "name": repo["name"],
        "default_branch": default,
        "branches": list(dict.fromkeys([default, *names])),
        "private": repo["private"],
        "description": repo.get("description") or "",
    }


def head(url: str, branch: str, token: str | None) -> str:
    if not branch or any(part in ("", ".", "..") for part in branch.split("/")):
        raise GitHubError("Select a valid branch.")
    record = _json(f"{parse_url(url)}/branches/{quote(branch, safe='')}", token)
    sha = record["commit"]["sha"]
    if not re.fullmatch("[a-f0-9]{40}", sha):
        raise GitHubError("Invalid commit identifier returned by GitHub.")
    return sha


def download(url: str, sha: str, token: str | None) -> bytes:
    """Pin the archive to a resolved commit. Never forward the OAuth token."""
    endpoint = f"{API}{parse_url(url)}/zipball/{sha}"
    try:
        response = httpx.get(endpoint, headers=_headers(token), timeout=15, follow_redirects=False)
        if response.status_code != 302:
            _check(response)
            raise GitHubError("Unexpected archive response from GitHub.")
        location = response.headers.get("Location", "")
        redirect = urlsplit(location)
        if redirect.scheme != "https" or redirect.netloc != "codeload.github.com":
            raise GitHubError("Unexpected archive destination from GitHub.")
        with httpx.stream(
            "GET",
            location,
            timeout=45,
            follow_redirects=False,
            headers={"Accept-Encoding": "identity"},
        ) as stream:
            _check(stream)
            data = bytearray()
            for part in stream.iter_raw(64 * 1024):
                if len(data) + len(part) > settings.max_upload_mb * 1024**2:
                    raise GitHubError("GitHub archive exceeds the upload limit.")
                data.extend(part)
        return bytes(data)
    except GitHubError:
        raise
    except (httpx.HTTPError, ValueError):
        raise GitHubError("Could not download the GitHub archive.") from None
