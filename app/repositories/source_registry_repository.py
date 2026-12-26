from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from supabase import Client

from app.core.database import get_supabase_client
from app.domain.raw_document import SourceType
from app.domain.source_registry import (
    AdapterStatus,
    SourceAcquisitionCheckpoint,
    SourceRegistration,
)
from app.repositories.exceptions import RepositoryError


class SourceRegistryRepository:
    """
    Repository for persisting and retrieving source registrations and acquisition checkpoints.
    Encapsulates all Supabase/PostgreSQL interactions and wraps errors in RepositoryError.
    """

    def __init__(self, client: Client | None = None) -> None:
        self._client = client if client is not None else get_supabase_client()

    # ------------------------------------------------------------------
    # Source Registration CRUD
    # ------------------------------------------------------------------

    def save_registration(self, registration: SourceRegistration) -> SourceRegistration:
        """
        Persist or upsert a SourceRegistration record into the database.
        """
        config_status = (
            registration.status.value
            if registration.status in (AdapterStatus.REGISTERED, AdapterStatus.ENABLED, AdapterStatus.DISABLED)
            else ("enabled" if registration.enabled else "disabled")
        )
        op_health = (
            registration.status.value
            if registration.status in (AdapterStatus.HEALTHY, AdapterStatus.DEGRADED, AdapterStatus.UNAVAILABLE)
            else "unavailable"
        )

        meta_dict = dict(registration.metadata)

        payload: dict[str, Any] = {
            "source_name": registration.source_name,
            "source_type": registration.source_type.value,
            "adapter_version": registration.adapter_version,
            "enabled": registration.enabled,
            "configuration_status": config_status,
            "operational_health": op_health,
            "metadata": meta_dict,
            "created_at": registration.registered_at.isoformat(),
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }

        try:
            response = self._client.table("source_registrations").upsert(payload).execute()
            if not response.data:
                raise RepositoryError("Failed to save SourceRegistration: empty response from database")
            return self._row_to_registration(response.data[0])
        except RepositoryError:
            raise
        except Exception as exc:
            raise RepositoryError(f"Database error while saving SourceRegistration '{registration.source_name}': {exc}") from exc

    def get_registration(self, source_name: str) -> SourceRegistration | None:
        """
        Retrieve a SourceRegistration by unique source_name natural key.
        """
        try:
            response = (
                self._client.table("source_registrations")
                .select("*")
                .eq("source_name", source_name)
                .execute()
            )
            if not response.data:
                return None
            return self._row_to_registration(response.data[0])
        except Exception as exc:
            raise RepositoryError(f"Database error while retrieving SourceRegistration '{source_name}': {exc}") from exc

    def list_registrations(self) -> tuple[SourceRegistration, ...]:
        """
        List all persisted source registrations.
        """
        try:
            response = self._client.table("source_registrations").select("*").execute()
            return tuple(self._row_to_registration(row) for row in response.data or [])
        except Exception as exc:
            raise RepositoryError(f"Database error while listing SourceRegistrations: {exc}") from exc

    def update_status(
        self,
        source_name: str,
        configuration_status: AdapterStatus | str | None = None,
        operational_health: AdapterStatus | str | None = None,
        enabled: bool | None = None,
    ) -> SourceRegistration:
        """
        Update the configuration status, operational health, and/or enabled flag of a source registration.
        """
        payload: dict[str, Any] = {
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
        if configuration_status is not None:
            val = configuration_status.value if isinstance(configuration_status, AdapterStatus) else str(configuration_status)
            payload["configuration_status"] = val
        if operational_health is not None:
            val = operational_health.value if isinstance(operational_health, AdapterStatus) else str(operational_health)
            payload["operational_health"] = val
        if enabled is not None:
            payload["enabled"] = bool(enabled)

        try:
            response = (
                self._client.table("source_registrations")
                .update(payload)
                .eq("source_name", source_name)
                .execute()
            )
            if not response.data:
                raise RepositoryError(f"SourceRegistration '{source_name}' not found for status update.")
            return self._row_to_registration(response.data[0])
        except RepositoryError:
            raise
        except Exception as exc:
            raise RepositoryError(f"Database error while updating status for '{source_name}': {exc}") from exc

    def delete_registration(self, source_name: str) -> bool:
        """
        Delete a source registration (and cascading checkpoints).
        Returns True if deleted, False if not found.
        """
        try:
            response = (
                self._client.table("source_registrations")
                .delete()
                .eq("source_name", source_name)
                .execute()
            )
            return bool(response.data and len(response.data) > 0)
        except Exception as exc:
            raise RepositoryError(f"Database error while deleting SourceRegistration '{source_name}': {exc}") from exc

    # ------------------------------------------------------------------
    # Checkpoint CRUD
    # ------------------------------------------------------------------

    def save_checkpoint(self, checkpoint: SourceAcquisitionCheckpoint) -> SourceAcquisitionCheckpoint:
        """
        Persist or upsert a SourceAcquisitionCheckpoint record.
        """
        payload: dict[str, Any] = {
            "source_name": checkpoint.source_name,
            "last_successful_retrieval_at": (
                checkpoint.last_successful_retrieval_at.isoformat()
                if checkpoint.last_successful_retrieval_at
                else None
            ),
            "last_attempted_retrieval_at": (
                checkpoint.last_attempted_retrieval_at.isoformat()
                if checkpoint.last_attempted_retrieval_at
                else None
            ),
            "cursor": checkpoint.cursor,
            "records_retrieved_last_run": checkpoint.records_retrieved_last_run,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }

        try:
            response = self._client.table("source_acquisition_checkpoints").upsert(payload).execute()
            if not response.data:
                raise RepositoryError("Failed to save SourceAcquisitionCheckpoint: empty response from database")
            return self._row_to_checkpoint(response.data[0])
        except RepositoryError:
            raise
        except Exception as exc:
            raise RepositoryError(f"Database error while saving checkpoint for '{checkpoint.source_name}': {exc}") from exc

    def get_checkpoint(self, source_name: str) -> SourceAcquisitionCheckpoint | None:
        """
        Retrieve the acquisition checkpoint for a source.
        """
        try:
            response = (
                self._client.table("source_acquisition_checkpoints")
                .select("*")
                .eq("source_name", source_name)
                .execute()
            )
            if not response.data:
                return None
            return self._row_to_checkpoint(response.data[0])
        except Exception as exc:
            raise RepositoryError(f"Database error while retrieving checkpoint for '{source_name}': {exc}") from exc

    def list_checkpoints(self) -> tuple[SourceAcquisitionCheckpoint, ...]:
        """
        List all persisted acquisition checkpoints.
        """
        try:
            response = self._client.table("source_acquisition_checkpoints").select("*").execute()
            return tuple(self._row_to_checkpoint(row) for row in response.data or [])
        except Exception as exc:
            raise RepositoryError(f"Database error while listing checkpoints: {exc}") from exc

    def delete_checkpoint(self, source_name: str) -> bool:
        """
        Delete an acquisition checkpoint by source_name.
        """
        try:
            response = (
                self._client.table("source_acquisition_checkpoints")
                .delete()
                .eq("source_name", source_name)
                .execute()
            )
            return bool(response.data and len(response.data) > 0)
        except Exception as exc:
            raise RepositoryError(f"Database error while deleting checkpoint for '{source_name}': {exc}") from exc

    # ------------------------------------------------------------------
    # Mapping Helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _row_to_registration(row: dict[str, Any]) -> SourceRegistration:
        reg_at_str = row.get("registered_at") or row.get("created_at")
        if isinstance(reg_at_str, str):
            registered_at = datetime.fromisoformat(reg_at_str.replace("Z", "+00:00"))
        else:
            registered_at = reg_at_str

        # Distinguish operational health vs configuration status
        op_health = row.get("operational_health")
        config_status = row.get("configuration_status")
        
        status = AdapterStatus.REGISTERED
        if op_health and op_health != "unavailable":
            try:
                status = AdapterStatus(op_health)
            except ValueError:
                status = AdapterStatus.REGISTERED
        elif config_status:
            try:
                status = AdapterStatus(config_status)
            except ValueError:
                status = AdapterStatus.REGISTERED

        metadata_dict = row.get("metadata") or {}
        meta_tuples = tuple((str(k), v) for k, v in metadata_dict.items())

        return SourceRegistration(
            source_name=row["source_name"],
            source_type=SourceType(row["source_type"]),
            adapter_version=row.get("adapter_version", "1.0.0"),
            status=status,
            enabled=bool(row.get("enabled", True)),
            metadata=meta_tuples,
            registered_at=registered_at,
        )

    @staticmethod
    def _row_to_checkpoint(row: dict[str, Any]) -> SourceAcquisitionCheckpoint:
        last_succ_str = row.get("last_successful_retrieval_at")
        last_succ = datetime.fromisoformat(last_succ_str.replace("Z", "+00:00")) if last_succ_str else None

        last_att_str = row.get("last_attempted_retrieval_at")
        last_att = datetime.fromisoformat(last_att_str.replace("Z", "+00:00")) if last_att_str else None

        return SourceAcquisitionCheckpoint(
            source_name=row["source_name"],
            last_successful_retrieval_at=last_succ,
            last_attempted_retrieval_at=last_att,
            cursor=row.get("cursor"),
            records_retrieved_last_run=int(row.get("records_retrieved_last_run", 0)),
        )
