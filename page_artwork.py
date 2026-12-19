"""Page-ID artwork operations using the shared project's target guards.

Call ``capture_target`` before opening a picker, prepare media
without changing authored state, then apply to that same target. The UI owns
session persistence; this module never writes compatibility manifests.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
from io import BytesIO
import logging
from pathlib import Path, PureWindowsPath
import shutil
from typing import TYPE_CHECKING, Callable, Mapping

from PIL import Image, ImageOps

from image_animation import _write_first_frame_png, _write_static_png, default_gif_settings
from project_model import PAGE_TYPES, ProjectModel
from project_session import ProjectSession, WorkTarget
from recent_media import image_content_key, remember_type_image
from transactional_io import atomic_copy_file, create_staging_directory

if TYPE_CHECKING:
    from PySide6.QtGui import QImage


_SUPPORTED_FORMATS = frozenset(("PNG", "JPEG", "BMP", "GIF"))
_LOGGER = logging.getLogger(__name__)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _same_artwork(source: Path, staged: Path) -> bool:
    try:
        return image_content_key(source) == image_content_key(staged)
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        return False


def _remove_artwork_staging(directory: Path, workspace: Path) -> None:
    directory = directory.resolve()
    directory.relative_to(workspace)
    if directory == workspace or not directory.name.startswith(".artwork-import-"):
        raise ValueError("Artwork staging directory is invalid.")
    if directory.is_dir():
        shutil.rmtree(directory)


@dataclass(frozen=True)
class _LetteringTarget(WorkTarget):
    source_path: Path = field(compare=False)
    displayed_path: Path = field(compare=False)
    pixel_size: tuple[int, int]
    media_type: str
    original_digest: str
    displayed_digest: str


@dataclass(frozen=True)
class PreparedArtworkImport:
    """Validated private media; ``abort`` also releases a canceled preparation.

    ``source_path`` identifies the input; ``asset_path`` is the staged original
    animated GIF or normalized static PNG. Metadata describes ``asset_path``.
    All staged paths expire after ``apply_import`` or ``abort``.
    """

    source_path: Path
    asset_path: Path
    preview_path: Path
    media_type: str
    animated: bool
    frame_count: int
    pixel_size: tuple[int, int]
    sha256: str
    _directory: Path
    _workspace: Path

    def abort(self) -> None:
        _remove_artwork_staging(self._directory, self._workspace)


@dataclass(frozen=True)
class PreparedStockTheme:
    """Four validated PNGs awaiting guarded application to the project."""

    _assets: tuple[tuple[str, Path, str], ...]
    _directory: Path
    _workspace: Path

    def abort(self) -> None:
        _remove_artwork_staging(self._directory, self._workspace)


class PageArtworkController:
    """Import, clear and derive artwork without changing another page's asset."""

    def __init__(self, session: ProjectSession):
        if session.project_root is None:
            raise ValueError("Artwork editing requires an isolated project workspace.")
        self.session = session
        self.project_root = session.project_root.resolve()

    def capture_target(self, page_id: str) -> WorkTarget:
        return self.session.capture_target(
            page_id, fields=("type", "artwork"), include_shared=False,
        )

    def lettering_source(self, page_id: str) -> Path:
        """Always start over the clean artwork, even after several edits."""
        return self._lettering_original(page_id)[0]

    def _lettering_original(self, page_id: str) -> tuple[Path, tuple[int, int], str]:
        artwork = self.session.project.get_page(page_id)["artwork"]
        source = self._resolve_reference(artwork.get("lettering", artwork).get("asset"))
        if source is None:
            raise FileNotFoundError("The original artwork is missing. Choose an image first.")
        with Image.open(source) as image:
            if getattr(image, "n_frames", 1) > 1:
                raise ValueError("Lettering requires a still image. Choose a static background first.")
            return source, image.size, Image.MIME.get(image.format, "image/png")

    def capture_lettering_target(self, page_id: str) -> _LetteringTarget:
        """Guard the files themselves as well as changes to the selected page."""
        target = self.capture_target(page_id)
        original, pixel_size, media_type = self._lettering_original(page_id)
        displayed = self.resolve_asset(page_id)
        if displayed is None:
            raise FileNotFoundError("The page artwork is missing. Choose an image first.")
        digest = _sha256(original)
        return _LetteringTarget(
            **vars(target), source_path=original, displayed_path=displayed,
            pixel_size=pixel_size, media_type=media_type, original_digest=digest,
            displayed_digest=digest if displayed == original else _sha256(displayed),
        )

    def apply_lettering(self, target: WorkTarget, layers: list[dict], image: QImage | None) -> bool:
        """Publish a full-size composite, or restore the exact original for an empty design."""
        if not self.session.target_is_current(target):
            return False
        if (not isinstance(layers, list) or bool(layers) != (image is not None)
                or not all(isinstance(layer, dict) for layer in layers)):
            raise ValueError("Supply both the text layers and their rendered image, or clear both.")
        applied = False
        directory = self._staging_directory()
        try:
            staged = directory / "lettering.png"
            if image is not None and not image.save(str(staged), "PNG"):
                raise OSError("Could not save the lettering image.")

            def apply(project: ProjectModel, page_id: str) -> None:
                nonlocal applied
                checked = self.capture_lettering_target(page_id)
                if isinstance(target, _LetteringTarget) and checked != target:
                    return
                artwork = project.get_page(page_id)["artwork"]
                if image is None and "lettering" not in artwork:
                    applied = True
                    return
                if image is not None and (image.width(), image.height()) != checked.pixel_size:
                    raise ValueError("Lettering must match the original image dimensions.")
                previous, _ = self._preserve_source(artwork["asset"], checked.displayed_path, checked.displayed_digest)
                source = artwork.get("lettering", {}).get("asset", previous)
                if image is None:
                    patch = {"asset": source, "media_type": checked.media_type, "lettering": None}
                else:
                    digest = _sha256(staged)
                    composite = previous if digest == checked.displayed_digest else self._store_asset(staged, digest)[0]
                    patch = {"asset": composite, "media_type": "image/png",
                             "lettering": {"asset": source, "layers": layers}}
                project.update_artwork(page_id, patch, retained_asset=previous)
                applied = True

            self.session.apply_result(target, apply)
            return applied
        finally:
            _remove_artwork_staging(directory, self.project_root)

    def _staging_directory(self) -> Path:
        return create_staging_directory(self.project_root, prefix=".artwork-import-")

    def stage_import(self, source: str | Path) -> PreparedArtworkImport:
        """Validate actual media and every frame before preparing replacement.

        Animated GIF bytes are retained exactly, including their loop and frame
        instructions. Static imports follow the established PNG conversion path.
        """
        source_path = Path(source).resolve()
        directory = self._staging_directory()
        try:
            copied_source = atomic_copy_file(source_path, directory / "source")
            with Image.open(copied_source) as image:
                actual_format = image.format
                if actual_format not in _SUPPORTED_FORMATS:
                    raise ValueError("Choose a PNG, JPEG, BMP or GIF image.")
                image.verify()
            with Image.open(copied_source) as image:
                frame_count = int(getattr(image, "n_frames", 1))
                for frame_index in range(frame_count):
                    image.seek(frame_index)
                    image.load()
            animated = actual_format == "GIF" and frame_count > 1
            if frame_count > 1 and not animated:
                raise ValueError("Animated images must be GIF files.")
            asset_path = directory / ("artwork.gif" if animated else "artwork.png")
            preview_path = directory / "preview.png"
            if animated:
                atomic_copy_file(copied_source, asset_path)
                _write_first_frame_png(asset_path, preview_path)
            else:
                _write_static_png(copied_source, asset_path)
                atomic_copy_file(asset_path, preview_path)
            with Image.open(asset_path) as image:
                pixel_size = image.size
            return PreparedArtworkImport(
                source_path=source_path, asset_path=asset_path, preview_path=preview_path,
                media_type="image/gif" if animated else "image/png", animated=animated,
                frame_count=frame_count, pixel_size=pixel_size, sha256=_sha256(asset_path),
                _directory=directory, _workspace=self.project_root,
            )
        except BaseException:
            directory.resolve().relative_to(self.project_root)
            shutil.rmtree(directory)
            raise

    def apply_import(self, target: WorkTarget, prepared: PreparedArtworkImport) -> bool:
        """Commit only a still-current target; always release prepared media.

        Selection, names and unrelated fields do not redirect or reject work.
        Artwork/type edits, deletion or project replacement invalidate it. New
        media uses a content-addressed path; existing source assets stay intact.
        """
        try:
            if prepared._workspace != self.project_root:
                raise ValueError("Prepared artwork belongs to another workspace.")
            if not prepared.asset_path.is_file():
                return False

            def apply(project: ProjectModel, page_id: str) -> None:
                if _sha256(prepared.asset_path) != prepared.sha256:
                    raise ValueError("Prepared artwork changed before it could be applied.")
                displaced = self._replace_artwork(project, page_id, prepared.asset_path, prepared.sha256, {
                    "media_type": prepared.media_type,
                    "placement": {},
                    "animation": default_gif_settings() if prepared.animated else {},
                })
                if displaced is not None:
                    self._remember_displaced(*displaced)

            return self.session.apply_result(target, apply)
        finally:
            prepared.abort()

    def apply_stock_theme(self, targets, files) -> bool:
        """Prepare all four assets before publishing one same-project snapshot."""
        targets = tuple(targets)
        if len(targets) != 4 or set(files) != {target.page_id for target in targets}:
            raise ValueError("A complete stock theme requires four distinct pages.")
        if not all(self.session.target_is_current(target) for target in targets):
            return False
        prepared = self.stage_stock_theme(files)
        return prepared is not None and self.apply_prepared_stock_theme(targets, prepared)

    def stage_stock_theme(
        self,
        files: Mapping[str, str | Path],
        *,
        cancelled: Callable[[], bool] | None = None,
    ) -> PreparedStockTheme | None:
        """Normalize four static assets off-thread without reading project state."""
        if len(files) != 4:
            raise ValueError("A complete stock theme requires four distinct pages.")
        directory = self._staging_directory()
        assets = []
        completed = False
        try:
            for index, (identity, path) in enumerate(files.items()):
                if cancelled is not None and cancelled():
                    return None
                with BytesIO(Path(path).read_bytes()) as source:
                    with Image.open(source) as image:
                        if image.format not in _SUPPORTED_FORMATS:
                            raise ValueError("Choose a PNG, JPEG, BMP or GIF image.")
                        if getattr(image, "n_frames", 1) != 1:
                            raise ValueError("Themes require static artwork.")
                        image.verify()
                    source.seek(0)
                    with Image.open(source) as image:
                        artwork = ImageOps.exif_transpose(image)
                        if artwork.mode not in ("RGB", "RGBA"):
                            artwork = artwork.convert("RGBA")
                        asset = directory / f"{index}.png"
                        artwork.save(asset, format="PNG", compress_level=3)
                assets.append((identity, asset, _sha256(asset)))
            if cancelled is not None and cancelled():
                return None
            completed = True
            return PreparedStockTheme(tuple(assets), directory, self.project_root)
        finally:
            if not completed:
                _remove_artwork_staging(directory, self.project_root)

    def apply_prepared_stock_theme(self, targets, prepared: PreparedStockTheme) -> bool:
        """Apply a prepared theme only to the original pages, then release it."""
        applied = False
        try:
            if prepared._workspace != self.project_root:
                raise ValueError("Prepared artwork belongs to another workspace.")
            targets = tuple(targets)
            if len(targets) != 4 or {identity for identity, _, _ in prepared._assets} != {
                target.page_id for target in targets
            }:
                raise ValueError("A complete stock theme requires four distinct pages.")

            def apply(project, _page_id):
                nonlocal applied
                if (tuple(page["id"] for page in project.pages) != tuple(t.page_id for t in targets)
                        or not all(self.session.target_is_current(t) for t in targets)):
                    return
                if any(_sha256(asset) != digest for _, asset, digest in prepared._assets):
                    raise ValueError("Prepared artwork changed before it could be applied.")
                candidate = ProjectModel.from_dict(project.to_dict())
                displaced = []
                for identity, asset, digest in prepared._assets:
                    previous = self._replace_artwork(candidate, identity, asset, digest, {
                        "media_type": "image/png", "animation": {},
                    })
                    if previous is not None:
                        displaced.append(previous)
                project.adopt_snapshot(candidate.to_dict(), kind="artwork")
                for previous in displaced:
                    self._remember_displaced(*previous)
                applied = True

            self.session.apply_result(targets[0], apply)
            return applied
        finally:
            prepared.abort()

    def _store_asset(self, source: Path, digest: str) -> tuple[str, Path]:
        relative = Path("artwork") / f"{digest}{source.suffix.lower()}"
        destination = (self.project_root / relative).resolve()
        destination.relative_to(self.project_root)
        if destination.exists():
            if not destination.is_file() or _sha256(destination) != digest:
                raise ValueError("An existing artwork asset is damaged.")
        else:
            atomic_copy_file(source, destination)
        return relative.as_posix(), destination

    def _preserve_source(self, reference: str, source: Path, digest: str) -> tuple[str, Path]:
        suffix = source.suffix.lower()
        if reference in (f"a/{digest[:32]}{suffix}", f"artwork/{digest}{suffix}"):
            return reference, source
        # Compatibility artwork can be overwritten by the next editor
        # projection. Give it an immutable name before applying the change.
        return self._store_asset(source, digest)

    def _replace_artwork(self, project, page_id, staged: Path, digest: str, patch):
        page = project.get_page(page_id)
        reference = page["artwork"].get("asset")
        source = self._resolve_reference(reference)
        previous = None
        if source is not None:
            current_digest = _sha256(source)
            if current_digest == digest or _same_artwork(source, staged):
                return None
            previous = self._preserve_source(reference, source, current_digest)
        relative, _ = self._store_asset(staged, digest)
        project.update_artwork(page_id, {"asset": relative, **patch},
                               retained_asset=previous[0] if previous is not None else None)
        if previous is not None:
            return page, previous[1]
        return None

    def _remember_displaced(self, page, source: Path) -> None:
        kind = page["type"]
        try:
            remember_type_image(self.project_root, kind, source,
                                page["name"] or PAGE_TYPES[kind].label, displaced=True)
        except (OSError, ValueError):
            # A cache failure leaves the canonical undo artwork owned by the project.
            _LOGGER.exception("Could not retain displaced page artwork")

    def remember_current_image(self, page_id: str) -> None:
        page = self.session.project.get_page(page_id)
        source = self._resolve_reference(page["artwork"].get("asset"))
        if source is not None:
            self._remember_displaced(page, source)

    def resolve_asset(self, page_id: str) -> Path | None:
        """Resolve a canonical relative reference within saved/workspace roots."""
        raw = self.session.project.get_page(page_id)["artwork"].get("asset")
        return self._resolve_reference(raw)

    def _resolve_reference(self, raw: str | None) -> Path | None:
        if not raw:
            return None
        if raw in self.session.project.to_dict()["recovery"].get("missing_resources", []):
            return None
        relative = Path(raw)
        windows_relative = PureWindowsPath(raw)
        if (relative.is_absolute() or windows_relative.drive or windows_relative.root
                or ".." in relative.parts or ".." in windows_relative.parts):
            return None
        roots = (self.session.asset_root, self.project_root)
        for root in roots:
            if root is None:
                continue
            resolved_root = root.resolve()
            candidate = (resolved_root / relative).resolve()
            try:
                candidate.relative_to(resolved_root)
            except ValueError:
                continue
            if candidate.is_file():
                return candidate
        return None

    def clear_image(self, page_id: str) -> bool:
        """Clear only this page's artwork state; retain all source media."""
        target = self.capture_target(page_id)
        if not self.session.project.get_page(page_id)["artwork"].get("asset"):
            return False
        def clear(project: ProjectModel, identity: str) -> None:
            page = project.get_page(identity)
            reference = page["artwork"].get("asset")
            source = self._resolve_reference(reference)
            previous = self._preserve_source(reference, source, _sha256(source)) if source is not None else None
            project.clear_artwork(identity, retained_asset=previous[0] if previous is not None else None)
            if previous is not None:
                self._remember_displaced(page, previous[1])

        return self.session.apply_result(target, clear)

    def can_restore_image(self, page_id: str) -> bool:
        previous = self.session.project.get_page(page_id)["recovery"].get("cleared_artwork", {})
        return self._resolve_reference(previous.get("asset")) is not None

    def restore_image(self, page_id: str) -> bool:
        target = self.session.capture_target(page_id, fields=("type", "artwork", "recovery"), include_shared=False)

        def restore(project: ProjectModel, identity: str) -> None:
            page = project.get_page(identity)
            reference = page["recovery"].get("cleared_artwork", {}).get("asset")
            if not reference:
                raise ValueError("There is no previous artwork to restore.")
            if self._resolve_reference(reference) is None:
                raise ValueError("The previous artwork file is missing.")
            displaced = self._resolve_reference(page["artwork"].get("asset"))
            project.restore_artwork(identity)
            if displaced is not None:
                self._remember_displaced(page, displaced)

        return self.session.apply_result(target, restore)
