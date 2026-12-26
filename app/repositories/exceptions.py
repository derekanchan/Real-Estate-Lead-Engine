from __future__ import annotations


class RepositoryError(Exception):
    """Base exception raised when a repository operation fails."""

    pass


class EntityNotFoundError(RepositoryError):
    """Raised when an entity with a specific identifier is not found."""

    pass


class DuplicateDocumentError(RepositoryError):
    """Raised when attempting to persist a RawDocument that violates a unique constraint (code 23505)."""

    pass
