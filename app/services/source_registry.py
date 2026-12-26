from __future__ import annotations

from typing import TYPE_CHECKING, Sequence

from app.domain.source_adapter import SourceAdapterConfig
from app.domain.source_registry import AdapterStatus, SourceRegistration
from app.services.source_adapter import SourceAdapter

if TYPE_CHECKING:
    from app.repositories.source_registry_repository import SourceRegistryRepository


class SourceRegistry:
    """
    Central, dependency-injectable registry for SourceAdapter instances and their lifecycle state.
    Provides registration, lookup, discovery, and enable/disable operations.
    Supports optional repository injection for durable database persistence and restart hydration.
    """

    def __init__(self, repository: SourceRegistryRepository | None = None) -> None:
        self._adapters: dict[str, SourceAdapter] = {}
        self._registrations: dict[str, SourceRegistration] = {}
        self._repository = repository

        if self._repository is not None:
            self._hydrate_from_repository()

    def _hydrate_from_repository(self) -> None:
        """Load persisted source registrations from the repository into memory on startup."""
        if self._repository is None:
            return
        persisted = self._repository.list_registrations()
        for reg in persisted:
            self._registrations[reg.source_name] = reg

    def register(
        self,
        adapter: SourceAdapter,
        config: SourceAdapterConfig | None = None,
    ) -> SourceRegistration:
        """
        Register a new SourceAdapter instance.
        Rejects duplicate source_name registrations to guarantee unique source identity.
        Persists registration to repository if configured.
        """
        name = adapter.source_name
        if not name or not str(name).strip():
            raise ValueError("Adapter must have a non-empty source_name.")

        if name in self._adapters:
            raise ValueError(f"SourceAdapter with source_name '{name}' is already registered.")

        # Check if already hydrated from repository
        existing_reg = self._registrations.get(name)

        cfg = config
        if cfg is None:
            cfg = getattr(adapter, "_config", None) or getattr(adapter, "config", None)

        if existing_reg is not None:
            # Preserve existing persisted lifecycle and health state
            is_enabled = existing_reg.enabled
            status = existing_reg.status
            version = existing_reg.adapter_version
            meta = existing_reg.metadata
            registered_at = existing_reg.registered_at
        else:
            is_enabled = cfg.enabled if cfg is not None else True
            version = cfg.adapter_version if cfg is not None else getattr(adapter, "adapter_version", "1.0.0")
            meta = cfg.metadata if cfg is not None else ()
            status = AdapterStatus.ENABLED if is_enabled else AdapterStatus.DISABLED
            registered_at = None

        registration = SourceRegistration(
            source_name=name,
            source_type=adapter.source_type,
            adapter_version=version,
            status=status,
            enabled=is_enabled,
            metadata=meta,
            registered_at=registered_at,
        )

        if self._repository is not None and existing_reg is None:
            registration = self._repository.save_registration(registration)

        self._adapters[name] = adapter
        self._registrations[name] = registration
        return registration

    def unregister(self, source_name: str) -> bool:
        """
        Remove a SourceAdapter from the registry by source_name.
        Returns True if removed, False if not found.
        """
        removed = False
        if source_name in self._adapters:
            del self._adapters[source_name]
            removed = True
        if source_name in self._registrations:
            del self._registrations[source_name]
            removed = True

        if self._repository is not None and removed:
            self._repository.delete_registration(source_name)

        return removed

    def get(self, source_name: str) -> SourceAdapter | None:
        """
        Retrieve a registered SourceAdapter instance by source_name.
        """
        return self._adapters.get(source_name)

    def get_registration(self, source_name: str) -> SourceRegistration | None:
        """
        Retrieve metadata and lifecycle status for a registered adapter.
        """
        return self._registrations.get(source_name)

    def list_all(self) -> Sequence[SourceAdapter]:
        """
        Return an immutable sequence of all registered SourceAdapter instances.
        """
        return tuple(self._adapters.values())

    def list_registrations(self) -> Sequence[SourceRegistration]:
        """
        Return an immutable sequence of all source registrations.
        """
        return tuple(self._registrations.values())

    def list_enabled(self) -> Sequence[SourceAdapter]:
        """
        Return an immutable sequence of all registered SourceAdapter instances that are currently enabled.
        """
        return tuple(
            adapter for name, adapter in self._adapters.items()
            if self._registrations.get(name) and self._registrations[name].enabled
        )

    def set_status(self, source_name: str, status: AdapterStatus) -> SourceRegistration:
        """
        Update the operational health or lifecycle status of a registered adapter.
        """
        if source_name not in self._registrations:
            raise KeyError(f"Source '{source_name}' is not registered.")

        current = self._registrations[source_name]
        is_enabled = current.enabled if status not in (AdapterStatus.ENABLED, AdapterStatus.DISABLED) else (status == AdapterStatus.ENABLED)

        updated = SourceRegistration(
            source_name=current.source_name,
            source_type=current.source_type,
            adapter_version=current.adapter_version,
            status=status,
            enabled=is_enabled,
            metadata=current.metadata,
            registered_at=current.registered_at,
        )

        if self._repository is not None:
            updated = self._repository.save_registration(updated)

        self._registrations[source_name] = updated
        return updated

    def enable(self, source_name: str) -> SourceRegistration:
        """
        Enable a registered source adapter, marking it active for acquisition.
        """
        if source_name not in self._registrations:
            raise KeyError(f"Source '{source_name}' is not registered.")

        current = self._registrations[source_name]
        updated = SourceRegistration(
            source_name=current.source_name,
            source_type=current.source_type,
            adapter_version=current.adapter_version,
            status=AdapterStatus.ENABLED,
            enabled=True,
            metadata=current.metadata,
            registered_at=current.registered_at,
        )

        if self._repository is not None:
            updated = self._repository.save_registration(updated)

        self._registrations[source_name] = updated
        return updated

    def disable(self, source_name: str) -> SourceRegistration:
        """
        Disable a registered source adapter, placing it on administrative hold.
        """
        if source_name not in self._registrations:
            raise KeyError(f"Source '{source_name}' is not registered.")

        current = self._registrations[source_name]
        updated = SourceRegistration(
            source_name=current.source_name,
            source_type=current.source_type,
            adapter_version=current.adapter_version,
            status=AdapterStatus.DISABLED,
            enabled=False,
            metadata=current.metadata,
            registered_at=current.registered_at,
        )

        if self._repository is not None:
            updated = self._repository.save_registration(updated)

        self._registrations[source_name] = updated
        return updated
