from __future__ import annotations

import base64
from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
import json
import logging
import re
import secrets
import time
import unicodedata
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Iterable
from urllib.parse import quote, urlsplit

from https_transport import CertificateConfigurationError, create_ssl_context
from publishing.base import Publisher
from publishing.expiration import GITHUB_PAGES_PROVIDER_ID
from publishing.github_auth import (
    GitHubAPI,
    GitHubConnectionService,
    GitHubFailureKind,
    GitHubOperationError,
    GitHubSession,
    _transport_error,
    classify_github_error,
)
from publishing.github_config import (
    GITHUB_REPOSITORY_NAME,
    GitHubApplicationConfiguration,
    github_application_configuration,
    github_pages_repository_name,
)
from publishing.models import PublishConfiguration, PublishResult
from publishing.destinations import DESTINATION_KEY, DestinationStore, destination_for, default_pages_url, public_path as validate_path, path_key
from publishing.github_collections import GitHubCollections
from project_timestamps import PROJECT_PUBLISHED_AT_KEY
from settings_store import (
    PUBLICATION_PROVIDER_KEY,
    PUBLICATION_VERIFIED_KEY,
    PUBLISHED_AT_KEY,
    PUBLISHED_EXPIRES_AT_KEY,
    PUBLISHED_GITHUB_OWNER_KEY,
    PUBLISHED_GITHUB_REPOSITORY_KEY,
    PUBLISHED_PAGE_URL_KEY,
    PUBLISHED_PUBLIC_PATH_KEY,
    PUBLISHED_SOURCE_FINGERPRINT_KEY,
    SettingsStore,
    empty_publication_settings,
)


PUBLICATION_PREFIX = ""
LEGACY_PUBLICATION_PREFIX = "letters"
PUBLICATION_MARKER = "lettersmith-publication.json"
REPOSITORY_MARKER = ".lettersmith-publishing.json"
PUBLIC_WARNING_KEY = "github_public_warning_acknowledged"
MAX_BLOB_BYTES = 90 * 1024 * 1024
MAX_BUNDLE_BYTES = 900 * 1024 * 1024
MAX_INLINE_TEXT_BYTES = 1024 * 1024
MAX_INLINE_TREE_BYTES = 4 * 1024 * 1024
MAX_PARALLEL_BLOB_UPLOADS = 4
MAX_PARALLEL_BLOB_BYTES = 128 * 1024 * 1024
_PUBLIC_PATH_PATTERN = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,78}[a-z0-9])?")
_UNSUPPORTED_SLUG_CHARACTERS = re.compile(r"[^a-z0-9]+")
_EXCLUDED_ROOT_FILES = {
    "lettersmith-publication.json",
    "lettersmith-build.json",
    "lettersmith-metadata.json",
    "prompt_writer_state.json",
}
_EXCLUDED_PUBLIC_FILES = {
    "gallery/pages/lettersmith-images.json",
    "gallery/sounds/lettersmith-sound.json",
}
_ROOT_INDEX = b"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Letter Smith</title></head>
<body><main><h1>Letter Smith</h1><p>Letters published with Letter Smith are available through their direct links.</p></main></body></html>
"""
_LOGGER = logging.getLogger(__name__)


def _published_files(build: Path) -> tuple[tuple[Path, str, int], ...]:
    files: list[tuple[Path, str, int]] = []
    total = 0
    for path in sorted(build.rglob("*"), key=lambda item: item.as_posix().casefold()):
        if not path.is_file():
            continue
        if path.is_symlink():
            raise GitHubOperationError(
                "invalid_build",
                "The generated letter contains an unsupported linked file.",
            )
        relative = path.relative_to(build).as_posix()
        relative_key = relative.casefold()
        if (
            relative_key in _EXCLUDED_ROOT_FILES
            or relative_key in _EXCLUDED_PUBLIC_FILES
        ):
            continue
        if relative_key.startswith("gallery/message/revisions/"):
            continue
        size = path.stat().st_size
        if size > MAX_BLOB_BYTES:
            raise GitHubOperationError(
                "file_too_large",
                f"The generated letter contains a file larger than {MAX_BLOB_BYTES // (1024 * 1024)} MB.",
                technical_details=f"path={relative}; bytes={size}",
            )
        total += size
        if total > MAX_BUNDLE_BYTES:
            raise GitHubOperationError(
                "bundle_too_large",
                "The generated letter is too large to publish through GitHub.",
                technical_details=f"bundle_bytes={total}",
            )
        files.append((path, relative, size))
    return tuple(files)


def _bundle_digest(files: Iterable[tuple[Path, str, int]]) -> str:
    digest = hashlib.sha256()
    for path, relative, _size in files:
        digest.update(relative.encode("utf-8"))
        digest.update(b"\0")
        with path.open("rb") as stream:
            while chunk := stream.read(1024 * 1024):
                digest.update(chunk)
        digest.update(b"\0")
    return digest.hexdigest()


def _git_blob_sha(content: bytes) -> str:
    header = f"blob {len(content)}\0".encode("ascii")
    return hashlib.sha1(header + content, usedforsecurity=False).hexdigest()


def _valid_public_path(value: object) -> str:
    try:
        return validate_path(value)
    except ValueError as error:
        raise GitHubOperationError(
            "invalid_publication_id",
            str(error),
        ) from error


def _project_publication_id(metadata: dict) -> str:
    project_id = str(metadata.get("project_id", "")).strip()
    try:
        return str(uuid.UUID(project_id))
    except (ValueError, AttributeError) as error:
        raise GitHubOperationError(
            "invalid_project_identity",
            "This letter needs a valid project identity before it can be published.",
        ) from error


def _slugify_title(value: object) -> str:
    title = unicodedata.normalize("NFKD", str(value or "").strip())
    ascii_title = title.encode("ascii", "ignore").decode("ascii").casefold()
    slug = _UNSUPPORTED_SLUG_CHARACTERS.sub("-", ascii_title).strip("-")[:80]
    slug = slug.rstrip("-")
    if not slug:
        raise GitHubOperationError(
            "invalid_public_title",
            "Add a letter title before publishing.",
        )
    return _valid_public_path(slug)


def _publication_path(metadata: dict) -> str:
    if str(metadata.get(PUBLICATION_PROVIDER_KEY, "")).strip() == GITHUB_PAGES_PROVIDER_ID:
        existing = str(metadata.get(PUBLISHED_PUBLIC_PATH_KEY, "")).strip()
        if existing:
            return _valid_public_path(existing)
    _project_publication_id(metadata)
    if metadata.get("_requested_public_path"):
        return _valid_public_path(metadata["_requested_public_path"])
    return _slugify_title(metadata.get("recipient_title", ""))


def _publication_prefix(repository: str, owner: str, public_path: str) -> str:
    user_site = github_pages_repository_name(owner)
    if repository.casefold() == user_site.casefold():
        return f"{public_path}/"
    if repository.casefold() == GITHUB_REPOSITORY_NAME.casefold():
        return f"{LEGACY_PUBLICATION_PREFIX}/{public_path}/"
    default_pages_url(owner, repository)
    return f"{public_path}/"


def _allocate_public_path(base: str, existing_paths: Iterable[str]) -> str:
    occupied = {
        path_key(str(path).split("/", 1)[0])
        for path in existing_paths
        if str(path).split("/", 1)[0]
    }
    if path_key(base) not in occupied:
        return base
    suffix = 2
    while True:
        suffix_text = f"-{suffix}"
        stem = base
        budget = 80 if _PUBLIC_PATH_PATTERN.fullmatch(base) else 180
        while len((stem + suffix_text).encode("utf-8")) > budget:
            stem = stem[:-1]
        candidate = f"{stem.rstrip('-')}{suffix_text}"
        if path_key(candidate) not in occupied:
            return _valid_public_path(candidate)
        suffix += 1


def _user_site_url(owner: str) -> str:
    repository = github_pages_repository_name(owner)
    return f"https://{repository.casefold()}"


def _publication_url(owner: str, repository: str, public_path: str) -> str:
    user_site = github_pages_repository_name(owner)
    if repository.casefold() == user_site.casefold():
        return f"{_user_site_url(owner)}/{quote(public_path)}/"
    if repository.casefold() == GITHUB_REPOSITORY_NAME.casefold():
        return (
            f"{_user_site_url(owner)}/{quote(repository)}/"
            f"{quote(LEGACY_PUBLICATION_PREFIX)}/{quote(public_path)}/"
        )
    return f"{default_pages_url(owner, repository)}/{quote(_valid_public_path(public_path), safe='')}/"


def _safe_pages_url(value: object) -> str:
    candidate = str(value or "").strip().rstrip("/")
    parsed = urlsplit(candidate)
    if (
        parsed.scheme.casefold() != "https"
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
    ):
        raise GitHubOperationError(
            "invalid_url",
            "GitHub did not return a valid public page address.",
        )
    return candidate


def _fetch_public_bytes(url: str, timeout: float) -> bytes | None:
    """Return None only when the server confirms the resource is absent."""
    request = urllib.request.Request(
        url,
        headers={"User-Agent": "LetterSmith/GitHub-Publisher", "Cache-Control": "no-cache"},
    )
    try:
        with urllib.request.urlopen(
            request, timeout=timeout, context=create_ssl_context()
        ) as response:
            status = int(response.status)
            if status in {404, 410}:
                return None
            if status != 200:
                raise GitHubOperationError(
                    "network",
                    "The public page could not be checked. Please retry.",
                    status=status,
                    technical_details=f"Public page returned HTTP {status}.",
                )
            return response.read()
    except CertificateConfigurationError as error:
        raise _transport_error(error) from error
    except urllib.error.HTTPError as error:
        if error.code in {404, 410}:
            return None
        raise _transport_error(error) from error
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        raise _transport_error(error) from error


class GitHubPagesPublisher(Publisher):
    def __init__(
        self,
        project_root: str | Path,
        session: GitHubSession,
        *,
        configuration: GitHubApplicationConfiguration | None = None,
        api: GitHubAPI | None = None,
        auth_service: GitHubConnectionService | None = None,
        connection_generation: int = 0,
        public_fetcher: Callable[[str, float], bytes | None] = _fetch_public_bytes,
        sleeper: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
        cancelled: Callable[[], bool] = lambda: False,
        verification_timeout: int = 180,
        persist_publication: bool = True,
        progress: Callable[[str], None] | None = None,
    ) -> None:
        self.project_root = Path(project_root).resolve()
        self.settings = SettingsStore(self.project_root)
        self.session = session
        self.configuration = configuration or github_application_configuration()
        self.api = api or GitHubAPI(session.token.access_token)
        self.auth_service = auth_service
        self.connection_generation = max(0, int(connection_generation))
        self.public_fetcher = public_fetcher
        self.sleeper = sleeper
        self.clock = clock
        self.cancelled = cancelled
        self.verification_timeout = max(1, int(verification_timeout))
        self.persist_publication = bool(persist_publication)
        self.progress = progress or (lambda detail: None)
        self.destination_store = DestinationStore(self.project_root)
        self.destination = None

    def is_configured(self) -> bool:
        return self.configuration.configured

    def _validated_destination(self, metadata):
        destination = destination_for(self.session, metadata, self.destination_store)
        service = GitHubCollections(self.session, self.api, self.destination_store, cancelled=self.cancelled)
        return service.validate(destination)

    def _migrated_metadata(self, metadata):
        primary = self.destination_store.primary(self.session.account.account_id, metadata)
        if primary:
            metadata = dict(metadata)
            metadata.update(published_destination=primary["destination"], published_public_path=primary["path"],
                published_page_url=primary["url"], published_github_repository=primary["destination"]["repository"])
        return metadata

    def preview(self, metadata: dict) -> dict:
        """Resolve a final card path without creating repositories or committing files."""
        metadata = self._migrated_metadata(metadata)
        self.destination = self._validated_destination(metadata)
        destination = self.destination
        _head, _tree_sha, tree, _initialized = self._current_tree(
            destination.owner, destination.repository, destination.branch)
        entries = {entry["path"]: entry for entry in tree}
        project_id = _project_publication_id(metadata)
        path = _publication_path(metadata)
        saved = bool(metadata.get(PUBLISHED_PUBLIC_PATH_KEY))
        if not saved:
            path = self._recover_public_path(destination.owner, destination.repository, project_id, entries) or _allocate_public_path(
                path, self._collection_entries(entries))
        return {"destination": destination.to_dict(), "path": path, "url": destination.url(path)}

    def _collection_entries(self, entries):
        prefix = self.destination.prefix if self.destination else ""
        return {path[len(prefix):]: value for path, value in entries.items() if path.startswith(prefix)}

    def configure(self, parent=None) -> PublishConfiguration:
        del parent
        repository = destination_for(self.session, {}, self.destination_store).repository
        return PublishConfiguration(
            configured=self.is_configured(),
            repository=(
                f"{self.session.account.login}/{repository}"
                if self.is_configured()
                else ""
            ),
            message=(
                ""
                if self.is_configured()
                else "GitHub publishing is not configured in this Letter Smith build."
            ),
        )

    def publish(self, build_dir: Path, metadata: dict) -> PublishResult:
        self.progress("1 of 3 · Checking the letter and publishing access…")
        metadata = self._migrated_metadata(metadata)
        build = Path(build_dir).resolve()
        owner = self.session.account.login
        target_repository = str(metadata.get(PUBLISHED_GITHUB_REPOSITORY_KEY) or github_pages_repository_name(owner))
        _LOGGER.info(
            "GitHub publishing started: account=%s repository=%s build=%s",
            owner,
            target_repository,
            build,
        )
        if not (build / "index.html").is_file():
            return PublishResult(
                False,
                message="The generated letter is incomplete.",
                error_code="invalid_build",
            )
        try:
            self.configuration.require_configured()
            previous_owner = str(
                metadata.get(PUBLISHED_GITHUB_OWNER_KEY, "")
            ).strip()
            previous_repository = str(
                metadata.get(PUBLISHED_GITHUB_REPOSITORY_KEY, "")
            ).strip()
            if previous_owner and (
                previous_owner.casefold() != owner.casefold()
            ):
                raise GitHubOperationError(
                    "repository_owner_mismatch",
                    "This letter was published from a different GitHub account. Reconnect that account before publishing it again.",
                    technical_details=(
                        f"expected_owner={previous_owner}; "
                        f"authenticated_owner={owner}"
                    ),
                )
            self.destination = self._validated_destination(metadata)
            target_repository = self.destination.repository
            project_id = _project_publication_id(metadata)
            requested_public_path = _publication_path(metadata)
            has_saved_publication = bool(
                str(metadata.get(PUBLICATION_PROVIDER_KEY, "")).strip()
                == GITHUB_PAGES_PROVIDER_ID
                and str(metadata.get(PUBLISHED_PUBLIC_PATH_KEY, "")).strip()
            )
            files = _published_files(build)
            if not any(relative == "index.html" for _path, relative, _size in files):
                raise GitHubOperationError(
                    "invalid_build",
                    "The generated letter is missing its main page.",
                )
            source_fingerprint = str(metadata.get("source_fingerprint", "")).strip()
            bundle_sha256 = _bundle_digest(files)
            repository_name = target_repository
            branch = self.destination.branch
            commit_sha, tree_sha, tree, initialized = self._current_tree(
                owner,
                repository_name,
                branch,
            )
            existing_entries = {
                str(entry.get("path", "")): entry
                for entry in tree
                if isinstance(entry, dict)
            }
            recovered_public_path = (
                None
                if has_saved_publication
                else self._recover_public_path(
                    owner, repository_name, project_id, existing_entries
                )
            )
            public_path = (
                requested_public_path
                if has_saved_publication
                else recovered_public_path
                or _allocate_public_path(
                    requested_public_path, self._collection_entries(existing_entries)
                )
            )
            confirmed = metadata.get("_confirmed_publication")
            if confirmed and (confirmed.get("destination") != self.destination.to_dict()
                    or confirmed.get("path") != public_path or confirmed.get("url") != self.destination.url(public_path)):
                raise GitHubOperationError("publication_conflict", "The destination or available path changed. Review the publishing preview again.")
            prefix = self.destination.prefix + public_path + "/"
            if has_saved_publication or recovered_public_path:
                aliases = [name for name, entry in self._collection_entries(existing_entries).items()
                           if path_key(name.split("/", 1)[0]) == path_key(public_path)
                           and (name.split("/", 1)[0] != public_path
                                or ("/" not in name and entry.get("type") != "tree"))]
                if aliases:
                    raise GitHubOperationError("publication_conflict", "Another file or folder conflicts with this letter's saved path. No files were changed.")
                target_entries = tuple(
                    entry
                    for entry in tree
                    if isinstance(entry, dict)
                    and str(entry.get("path", "")).startswith(prefix)
                    and str(entry.get("type", "")) == "blob"
                )
                self._validated_remote_marker(
                    owner,
                    repository_name,
                    prefix,
                    project_id,
                    public_path,
                    target_entries,
                )
                if not target_entries:
                    _LOGGER.warning(
                        "Saved GitHub publication path is missing remotely; recreating it: %s",
                        prefix,
                    )
            nonce = secrets.token_urlsafe(18)
            published_at = datetime.now(timezone.utc).isoformat()
            marker = json.dumps(
                {
                    "schema_version": 2,
                    "provider": GITHUB_PAGES_PROVIDER_ID,
                    "project_id": project_id,
                    "public_path": public_path,
                    "title": str(metadata.get("recipient_title") or ""),
                    "recipient": str(metadata.get("recipient_name") or ""),
                    "published_at": published_at,
                    "source_fingerprint": source_fingerprint,
                    "bundle_sha256": bundle_sha256,
                    "deployment_nonce": nonce,
                },
                ensure_ascii=True,
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")
            self.progress("2 of 3 · Uploading the letter…")
            updates = self._tree_updates(
                owner,
                repository_name,
                files,
                prefix,
                marker,
                existing_entries,
                include_root_index=(
                    self.destination.root + "index.html" not in existing_entries
                ),
            )
            new_tree = self.api.request(
                "POST",
                f"/repos/{quote(owner)}/{quote(repository_name)}/git/trees",
                {"base_tree": tree_sha, "tree": updates},
                expected=(201,),
            )
            new_tree_sha = str(new_tree.get("sha", "")).strip()
            if not new_tree_sha:
                raise GitHubOperationError(
                    "invalid_response",
                    "GitHub did not confirm the uploaded letter files.",
                )
            commit = self.api.request(
                "POST",
                f"/repos/{quote(owner)}/{quote(repository_name)}/git/commits",
                {
                    "message": "Update published Letter Smith letter",
                    "tree": new_tree_sha,
                    "parents": [commit_sha],
                },
                expected=(201,),
            )
            new_commit_sha = str(commit.get("sha", "")).strip()
            if not new_commit_sha:
                raise GitHubOperationError(
                    "invalid_response",
                    "GitHub did not confirm the published letter update.",
                )
            self.api.request(
                "PATCH",
                f"/repos/{quote(owner)}/{quote(repository_name)}/git/refs/heads/{quote(branch, safe='')}",
                {"sha": new_commit_sha, "force": False},
            )
            url = self.destination.url(public_path)
            index_bytes = (build / "index.html").read_bytes()
            self.progress("3 of 3 · Waiting for the public page and verifying its contents…")
            if not self._verify_publication(url, marker, index_bytes, nonce):
                raise GitHubOperationError(
                    "publication_timeout",
                    "GitHub received the letter, but the public page was not ready in time. Your local letter is unchanged.",
                )
            publication = {
                DESTINATION_KEY: self.destination.to_dict(),
                PUBLISHED_PAGE_URL_KEY: url,
                PUBLISHED_PUBLIC_PATH_KEY: public_path,
                PUBLISHED_AT_KEY: published_at,
                PROJECT_PUBLISHED_AT_KEY: published_at,
                PUBLISHED_EXPIRES_AT_KEY: "",
                PUBLICATION_PROVIDER_KEY: GITHUB_PAGES_PROVIDER_ID,
                PUBLICATION_VERIFIED_KEY: True,
                PUBLISHED_SOURCE_FINGERPRINT_KEY: source_fingerprint,
                PUBLISHED_GITHUB_OWNER_KEY: owner,
                PUBLISHED_GITHUB_REPOSITORY_KEY: repository_name,
            }
            if self.persist_publication:
                self.settings.update_fields(publication)
            if self.auth_service is not None:
                self.auth_service.record_operation_success(
                    self.session,
                    expected_generation=self.connection_generation or None,
                )
            _LOGGER.info(
                "GitHub publishing succeeded: account=%s repository=%s "
                "public_path=%s",
                owner,
                repository_name,
                public_path,
            )
            return PublishResult(
                True,
                url=url,
                public_path=public_path,
                provider=GITHUB_PAGES_PROVIDER_ID,
                published_at=published_at,
                expires_at="",
                source_fingerprint=source_fingerprint,
                owner=owner,
                repository=repository_name,
                destination=self.destination.to_dict(),
                verified=True,
                message="Published with GitHub.",
            )
        except GitHubOperationError as error:
            _LOGGER.error(
                "GitHub publishing failed: code=%s status=%s details=%s",
                error.code,
                error.status,
                error.technical_details,
            )
            if (
                self.auth_service is not None
                and classify_github_error(error) != GitHubFailureKind.FATAL
            ):
                self.auth_service.record_operation_error(
                    error,
                    self.session,
                    expected_generation=self.connection_generation or None,
                )
            return PublishResult(
                False,
                message=error.user_message,
                technical_details=error.technical_details,
                error_code=error.code,
            )
        except (OSError, ValueError) as error:
            return PublishResult(
                False,
                message=str(error) if isinstance(error, ValueError) else "The generated letter could not be prepared for GitHub. Your local letter is unchanged.",
                technical_details=f"{type(error).__name__}: {error}",
                error_code="invalid_build",
            )

    def unpublish(self, metadata: dict) -> PublishResult:
        metadata = self._migrated_metadata(metadata)
        owner = self.session.account.login
        try:
            self.configuration.require_configured()
            project_id = _project_publication_id(metadata)
            previous_owner = str(
                metadata.get(PUBLISHED_GITHUB_OWNER_KEY, "")
            ).strip()
            repository_name = str(
                metadata.get(PUBLISHED_GITHUB_REPOSITORY_KEY, "")
            ).strip()
            public_path = _valid_public_path(
                metadata.get(PUBLISHED_PUBLIC_PATH_KEY, "")
            )
            if not previous_owner or not repository_name:
                raise GitHubOperationError(
                    "missing_publication_identity",
                    "This letter does not have complete GitHub publication details.",
                )
            if previous_owner.casefold() != owner.casefold():
                raise GitHubOperationError(
                    "repository_owner_mismatch",
                    "This letter was published from a different GitHub account. Reconnect that account before unpublishing it.",
                    technical_details=(
                        f"expected_owner={previous_owner}; authenticated_owner={owner}"
                    ),
                )
            self.destination = self._validated_destination(metadata)
            prefix = self.destination.prefix + public_path + "/"
            url = self.destination.url(public_path)
            saved_url = f"{_safe_pages_url(metadata.get(PUBLISHED_PAGE_URL_KEY, ''))}/"
            confirmed_url = f"{_safe_pages_url(metadata.get('_confirmed_unpublish_url', saved_url))}/"
            if saved_url != url or confirmed_url != url:
                raise GitHubOperationError(
                    "publication_conflict",
                    "The saved public link does not match this letter's GitHub publication identity.",
                )

            repository = self.api.request(
                "GET",
                f"/repos/{quote(owner)}/{quote(repository_name)}",
            )
            branch = self.destination.branch
            commit_sha, tree_sha, tree, _initialized = self._current_tree(
                owner,
                repository_name,
                branch,
            )
            target_entries = [
                entry
                for entry in tree
                if isinstance(entry, dict)
                and str(entry.get("path", "")).startswith(prefix)
                and str(entry.get("type", "")) == "blob"
            ]
            marker_bytes = self._validated_remote_marker(
                owner,
                repository_name,
                prefix,
                project_id,
                public_path,
                target_entries,
            )

            index_entry = next(
                (
                    entry
                    for entry in target_entries
                    if str(entry.get("path", "")) == f"{prefix}index.html"
                ),
                None,
            )
            index_bytes = (
                self._remote_blob_bytes(
                    owner,
                    repository_name,
                    str(index_entry.get("sha", "")),
                )
                if index_entry is not None
                else None
            )
            if target_entries:
                updates = [
                    {
                        "path": str(entry["path"]),
                        "mode": "100644",
                        "type": "blob",
                        "sha": None,
                    }
                    for entry in target_entries
                ]
                new_tree = self.api.request(
                    "POST",
                    f"/repos/{quote(owner)}/{quote(repository_name)}/git/trees",
                    {"base_tree": tree_sha, "tree": updates},
                    expected=(201,),
                )
                new_tree_sha = str(new_tree.get("sha", "")).strip()
                if not new_tree_sha:
                    raise GitHubOperationError(
                        "invalid_response",
                        "GitHub did not confirm the publication removal.",
                    )
                commit = self.api.request(
                    "POST",
                    f"/repos/{quote(owner)}/{quote(repository_name)}/git/commits",
                    {
                        "message": "Unpublish Letter Smith letter",
                        "tree": new_tree_sha,
                        "parents": [commit_sha],
                    },
                    expected=(201,),
                )
                new_commit_sha = str(commit.get("sha", "")).strip()
                if not new_commit_sha:
                    raise GitHubOperationError(
                        "invalid_response",
                        "GitHub did not confirm the publication removal commit.",
                    )
                self.api.request(
                    "PATCH",
                    f"/repos/{quote(owner)}/{quote(repository_name)}/git/refs/heads/{quote(branch, safe='')}",
                    {"sha": new_commit_sha, "force": False},
                )

            nonce = secrets.token_urlsafe(18)
            if not self._verify_unpublication(
                url,
                marker_bytes,
                index_bytes,
                nonce,
            ):
                raise GitHubOperationError(
                    "unpublication_timeout",
                    "GitHub removed the publication files, but the public link still served the letter. Local publication details were kept so you can retry.",
                )
            self.settings.update_fields(empty_publication_settings())
            if self.auth_service is not None:
                self.auth_service.record_operation_success(
                    self.session,
                    expected_generation=self.connection_generation or None,
                )
            _LOGGER.info(
                "GitHub unpublish succeeded: account=%s repository=%s public_path=%s",
                owner,
                repository_name,
                public_path,
            )
            return PublishResult(
                True,
                owner=owner,
                repository=repository_name,
                message="The online copy was removed. The local letter was preserved.",
            )
        except GitHubOperationError as error:
            _LOGGER.error(
                "GitHub unpublish failed: code=%s status=%s details=%s",
                error.code,
                error.status,
                error.technical_details,
            )
            if (
                self.auth_service is not None
                and classify_github_error(error) != GitHubFailureKind.FATAL
            ):
                self.auth_service.record_operation_error(
                    error,
                    self.session,
                    expected_generation=self.connection_generation or None,
                )
            return PublishResult(
                False,
                message=error.user_message,
                technical_details=error.technical_details,
                error_code=error.code,
            )
        except (OSError, ValueError) as error:
            return PublishResult(
                False,
                message="The GitHub publication details are invalid. The local letter was unchanged.",
                technical_details=f"{type(error).__name__}: {error}",
                error_code="invalid_publication",
            )

    def _remote_blob_bytes(
        self,
        owner: str,
        repository: str,
        sha: str,
    ) -> bytes:
        if not sha:
            raise GitHubOperationError(
                "invalid_response",
                "GitHub did not return a remote publication file identity.",
            )
        response = self.api.request(
            "GET",
            f"/repos/{quote(owner)}/{quote(repository)}/git/blobs/{quote(sha)}",
        )
        if str(response.get("encoding", "")).casefold() != "base64":
            raise GitHubOperationError(
                "invalid_response",
                "GitHub returned an unsupported publication file encoding.",
            )
        try:
            encoded = "".join(str(response.get("content", "")).split())
            return base64.b64decode(encoded, validate=True)
        except (ValueError, TypeError) as error:
            raise GitHubOperationError(
                "invalid_response",
                "GitHub returned invalid publication file content.",
            ) from error

    def _recover_public_path(
        self,
        owner: str,
        repository: str,
        project_id: str,
        existing_entries: dict[str, dict],
    ) -> str | None:
        """Find an upload committed before its local verification completed."""
        matches: list[str] = []
        for path, entry in self._collection_entries(existing_entries).items():
            public_path, _separator, name = path.partition("/")
            if (
                name != PUBLICATION_MARKER
                or entry.get("type") != "blob"
            ):
                continue
            try:
                _valid_public_path(public_path)
            except GitHubOperationError:
                continue
            marker = self._remote_blob_bytes(
                owner, repository, str(entry.get("sha", ""))
            )
            try:
                payload = json.loads(marker.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                continue
            if (
                isinstance(payload, dict)
                and str(payload.get("project_id", "")).strip().casefold()
                == project_id.casefold()
            ):
                matches.append(public_path)
        if len(matches) > 1:
            raise GitHubOperationError(
                "publication_conflict",
                "More than one online copy belongs to this letter. Resolve the duplicate copies before publishing again.",
            )
        return matches[0] if matches else None

    def _validated_remote_marker(
        self,
        owner: str,
        repository: str,
        prefix: str,
        project_id: str,
        public_path: str,
        target_entries: Iterable[dict],
    ) -> bytes | None:
        entries = tuple(target_entries)
        marker_path = f"{prefix}{PUBLICATION_MARKER}"
        marker_entry = next(
            (
                entry
                for entry in entries
                if str(entry.get("path", "")) == marker_path
            ),
            None,
        )
        if entries and marker_entry is None:
            raise GitHubOperationError(
                "publication_conflict",
                "The saved public link points to files that are not owned by this letter.",
            )
        if marker_entry is None:
            return None
        marker_bytes = self._remote_blob_bytes(
            owner,
            repository,
            str(marker_entry.get("sha", "")),
        )
        try:
            marker_payload = json.loads(marker_bytes.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise GitHubOperationError(
                "publication_conflict",
                "The remote publication identity could not be verified.",
            ) from error
        remote_project_id = str(marker_payload.get("project_id", "")).strip()
        remote_public_path = str(marker_payload.get("public_path", "")).strip()
        legacy_match = not remote_project_id and public_path == project_id
        if (
            remote_public_path != public_path
            or (
                remote_project_id
                and remote_project_id.casefold() != project_id.casefold()
            )
            or (not remote_project_id and not legacy_match)
        ):
            raise GitHubOperationError(
                "publication_conflict",
                "The remote publication belongs to a different letter.",
            )
        return marker_bytes

    def _ensure_repository(self, name: str) -> tuple[dict, bool]:
        owner = self.session.account.login
        path = f"/repos/{quote(owner)}/{quote(name)}"
        try:
            repository = self.api.request("GET", path)
            created = False
        except GitHubOperationError as error:
            if error.code != "not_found":
                raise
            raise GitHubOperationError("collection_setup_required", "Choose and confirm a publishing collection before creating a repository.") from error
        if repository.get("private") is True:
            raise GitHubOperationError(
                "repository_private",
                f"{name} exists but is private. GitHub Pages requires a public user-site project.",
            )
        if repository.get("archived") is True or repository.get("disabled") is True:
            raise GitHubOperationError(
                "repository_unavailable",
                f"{name} is unavailable for updates on GitHub.",
            )
        if not str(repository.get("name", "")).strip():
            raise GitHubOperationError(
                "invalid_response",
                "GitHub did not return usable publishing-project information.",
            )
        return repository, created

    def _current_tree(
        self,
        owner: str,
        repository: str,
        branch: str,
    ) -> tuple[str, str, list, bool]:
        ref_path = (
            f"/repos/{quote(owner)}/{quote(repository)}/git/ref/heads/"
            f"{quote(branch, safe='')}"
        )
        initialized = False
        try:
            reference = self.api.request("GET", ref_path)
        except GitHubOperationError as error:
            if error.code != "not_found":
                raise
            raise GitHubOperationError("collection_setup_required", "The publishing branch is empty or unavailable. Initialize it on GitHub, then review collection setup.") from error
        commit_sha = str(reference.get("object", {}).get("sha", "")).strip()
        if not commit_sha:
            raise GitHubOperationError(
                "invalid_response",
                "GitHub did not return the publishing branch state.",
            )
        commit = self.api.request(
            "GET",
            f"/repos/{quote(owner)}/{quote(repository)}/git/commits/{quote(commit_sha)}",
        )
        tree_sha = str(commit.get("tree", {}).get("sha", "")).strip()
        if not tree_sha:
            raise GitHubOperationError(
                "invalid_response",
                "GitHub did not return the publishing file state.",
            )
        tree_response = self.api.request(
            "GET",
            f"/repos/{quote(owner)}/{quote(repository)}/git/trees/{quote(tree_sha)}?recursive=1",
        )
        if tree_response.get("truncated") is True:
            raise GitHubOperationError(
                "repository_too_large",
                "The Letter Smith publishing project is too large to update safely.",
            )
        tree = tree_response.get("tree", [])
        if not isinstance(tree, list):
            raise GitHubOperationError(
                "invalid_response",
                "GitHub returned an invalid publishing file list.",
            )
        return commit_sha, tree_sha, tree, initialized

    def _tree_updates(
        self,
        owner: str,
        repository: str,
        files: tuple[tuple[Path, str, int], ...],
        prefix: str,
        marker: bytes,
        existing_entries: dict[str, dict],
        *,
        include_root_index: bool,
    ) -> list[dict[str, object]]:
        payloads = {
            f"{prefix}{relative}": path.read_bytes()
            for path, relative, _size in files
        }
        payloads[f"{prefix}{PUBLICATION_MARKER}"] = marker
        site_root = self.destination.root if self.destination else ""
        payloads[site_root + REPOSITORY_MARKER] = json.dumps(
            {"schema_version": 1, "application": "Letter Smith"},
            ensure_ascii=True,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        payloads[site_root + ".nojekyll"] = b"\n"
        if include_root_index:
            payloads[site_root + "index.html"] = _ROOT_INDEX

        updates: list[dict[str, object]] = []
        target_paths = set(payloads)
        for path, entry in existing_entries.items():
            object_type = str(entry.get("type", ""))
            if path.startswith(prefix) and object_type == "blob" and path not in target_paths:
                updates.append(
                    {"path": path, "mode": "100644", "type": "blob", "sha": None}
                )

        existing_blob_shas = {
            str(entry.get("sha", "")).strip()
            for entry in existing_entries.values()
            if str(entry.get("type", "")) == "blob"
            and str(entry.get("sha", "")).strip()
        }
        binary_uploads: list[tuple[str, bytes]] = []
        inline_bytes = 0
        for path, content in sorted(payloads.items()):
            content_sha = _git_blob_sha(content)
            existing = existing_entries.get(path, {})
            if (
                str(existing.get("type", "")) == "blob"
                and str(existing.get("sha", "")).strip() == content_sha
            ):
                continue
            if content_sha in existing_blob_shas:
                updates.append(
                    {
                        "path": path,
                        "mode": "100644",
                        "type": "blob",
                        "sha": content_sha,
                    }
                )
                continue
            text: str | None = None
            if (
                len(content) <= MAX_INLINE_TEXT_BYTES
                and inline_bytes + len(content) <= MAX_INLINE_TREE_BYTES
            ):
                try:
                    text = content.decode("utf-8")
                except UnicodeDecodeError:
                    pass
            if text is not None:
                inline_bytes += len(content)
                updates.append(
                    {
                        "path": path,
                        "mode": "100644",
                        "type": "blob",
                        "content": text,
                    }
                )
                continue
            binary_uploads.append((path, content))

        uploaded_shas: dict[str, str] = {}
        if binary_uploads:
            self._raise_if_cancelled()
            largest_upload = max(len(content) for _path, content in binary_uploads)
            memory_worker_limit = max(1, MAX_PARALLEL_BLOB_BYTES // largest_upload)
            worker_count = min(
                MAX_PARALLEL_BLOB_UPLOADS,
                memory_worker_limit,
                len(binary_uploads),
            )
            with ThreadPoolExecutor(
                max_workers=worker_count,
                thread_name_prefix="lettersmith-github-blob",
            ) as executor:
                futures = {}
                try:
                    for path, content in binary_uploads:
                        self._raise_if_cancelled()
                        future = executor.submit(
                            self._upload_blob,
                            owner,
                            repository,
                            path,
                            content,
                        )
                        futures[future] = path
                    for future in as_completed(futures):
                        path = futures[future]
                        uploaded_shas[path] = future.result()
                        self._raise_if_cancelled()
                except Exception:
                    for future in futures:
                        future.cancel()
                    raise
        for path, _content in binary_uploads:
            updates.append(
                {
                    "path": path,
                    "mode": "100644",
                    "type": "blob",
                    "sha": uploaded_shas[path],
                }
            )
        return updates

    def _upload_blob(
        self,
        owner: str,
        repository: str,
        path: str,
        content: bytes,
    ) -> str:
        self._raise_if_cancelled()
        blob = self.api.request(
            "POST",
            f"/repos/{quote(owner)}/{quote(repository)}/git/blobs",
            {
                "content": base64.b64encode(content).decode("ascii"),
                "encoding": "base64",
            },
            expected=(201,),
        )
        self._raise_if_cancelled()
        sha = str(blob.get("sha", "")).strip()
        if not sha:
            raise GitHubOperationError(
                "upload_failure",
                "GitHub did not confirm an uploaded letter file.",
                technical_details=f"path={path}",
            )
        return sha

    def _raise_if_cancelled(self) -> None:
        if self.cancelled():
            raise GitHubOperationError(
                "publication_cancelled",
                "Publishing was canceled. Your local letter is unchanged.",
            )

    def _ensure_pages(self, owner: str, repository: str, branch: str) -> str:
        pages = self.api.request("GET", f"/repos/{quote(owner)}/{quote(repository)}/pages")
        source = pages.get("source") or {}
        if pages.get("build_type") == "workflow" or source.get("branch") != branch or source.get("path") not in ("/", "/docs"):
            raise GitHubOperationError("collection_setup_required", "Review the Pages source in collection setup. It has not been changed.")
        return _safe_pages_url(pages.get("html_url", ""))

    def _verify_publication(
        self,
        url: str,
        marker: bytes,
        index: bytes,
        nonce: str,
    ) -> bool:
        deadline = self.clock() + self.verification_timeout
        marker_url = f"{url}{quote(PUBLICATION_MARKER)}?lettersmith={quote(nonce)}"
        index_url = f"{url}index.html?lettersmith={quote(nonce)}"
        while self.clock() < deadline:
            if self.cancelled():
                raise GitHubOperationError(
                    "publication_cancelled",
                    "Publishing was canceled. Your local letter is unchanged.",
                )
            hosted_marker = self.public_fetcher(marker_url, 6.0)
            if hosted_marker == marker:
                hosted_index = self.public_fetcher(index_url, 6.0)
                if hosted_index == index:
                    return True
            self._wait(3.0)
        return False

    def _verify_unpublication(
        self,
        url: str,
        marker: bytes | None,
        index: bytes | None,
        nonce: str,
    ) -> bool:
        # Changed content is not proof of removal; both resources must be absent.
        del marker, index
        deadline = self.clock() + self.verification_timeout
        marker_url = f"{url}{quote(PUBLICATION_MARKER)}?lettersmith={quote(nonce)}"
        index_url = f"{url}index.html?lettersmith={quote(nonce)}"
        while self.clock() < deadline:
            if self.cancelled():
                raise GitHubOperationError(
                    "publication_cancelled",
                    "Unpublishing was canceled. Your local letter is unchanged.",
                )
            hosted_marker = self.public_fetcher(marker_url, 6.0)
            if hosted_marker is None:
                hosted_index = self.public_fetcher(index_url, 6.0)
                if hosted_index is None:
                    return True
            self._wait(3.0)
        return False

    def _wait(self, seconds: float) -> None:
        remaining = max(0.0, seconds)
        while remaining > 0:
            if self.cancelled():
                raise GitHubOperationError(
                    "publication_cancelled",
                    "Publishing was canceled. Your local letter is unchanged.",
                )
            duration = min(0.25, remaining)
            self.sleeper(duration)
            remaining -= duration


__all__ = [
    "GITHUB_PAGES_PROVIDER_ID",
    "GitHubPagesPublisher",
    "LEGACY_PUBLICATION_PREFIX",
    "PUBLICATION_MARKER",
    "PUBLICATION_PREFIX",
    "PUBLIC_WARNING_KEY",
    "REPOSITORY_MARKER",
]
