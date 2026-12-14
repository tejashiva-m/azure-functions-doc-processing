"""Configuration and secrets access.

Production pattern (Azure): the Function App runs with a system-assigned
managed identity, granted the **Key Vault Secrets User** RBAC role on the
vault. Secrets are read with ``DefaultAzureCredential`` — no connection
strings or keys in app settings. Some settings can also use Key Vault
references in app settings (see ``infra/main.bicep``).

Local pattern (this demo): ``KEY_VAULT_URL`` is unset, so every secret
falls back to an environment variable. The Azure SDK imports are guarded,
so nothing here requires ``azure-identity`` / ``azure-keyvault-secrets``
to be installed locally.
"""

from __future__ import annotations

import os
from dataclasses import dataclass

try:  # Optional: only present in the Azure deployment image.
    from azure.identity import DefaultAzureCredential
    from azure.keyvault.secrets import SecretClient

    _AZURE_SDK_AVAILABLE = True
except ImportError:  # pragma: no cover - exercised implicitly locally
    DefaultAzureCredential = None  # type: ignore[assignment]
    SecretClient = None  # type: ignore[assignment]
    _AZURE_SDK_AVAILABLE = False


def _env_name(secret_name: str) -> str:
    """Map a Key Vault secret name to its local env-var equivalent."""
    return secret_name.upper().replace("-", "_")


def get_secret(secret_name: str, default: str | None = None) -> str | None:
    """Read a secret from Key Vault when configured, else from the env.

    Key Vault is used only when ``KEY_VAULT_URL`` is set *and* the Azure
    SDK is installed. Authentication is via managed identity
    (``DefaultAzureCredential``); the identity needs the
    **Key Vault Secrets User** role on the vault.
    """
    vault_url = os.environ.get("KEY_VAULT_URL")
    if vault_url and _AZURE_SDK_AVAILABLE:
        credential = DefaultAzureCredential()
        client = SecretClient(vault_url=vault_url, credential=credential)
        return client.get_secret(secret_name).value
    return os.environ.get(_env_name(secret_name), default)


@dataclass(frozen=True)
class Settings:
    """Runtime settings, sourced from app settings / environment."""

    storage_account_name: str | None
    incoming_container: str
    processed_container: str
    process_queue: str
    key_vault_url: str | None
    search_endpoint: str | None  # Azure AI Search, when indexing is enabled

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            storage_account_name=os.environ.get("STORAGE_ACCOUNT_NAME"),
            incoming_container=os.environ.get("INCOMING_CONTAINER", "incoming"),
            processed_container=os.environ.get(
                "PROCESSED_CONTAINER", "processed"
            ),
            process_queue=os.environ.get("PROCESS_QUEUE", "process-document"),
            key_vault_url=os.environ.get("KEY_VAULT_URL"),
            search_endpoint=os.environ.get("SEARCH_ENDPOINT"),
        )
