"""App settings: provider catalog, default provider per stage, API keys."""

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from shortfilm.api.deps import SessionDep
from shortfilm.models import Stage
from shortfilm.providers import registry
from shortfilm.providers.base import ProviderInfo
from shortfilm.secrets import SecretStore

router = APIRouter(prefix="/api/settings", tags=["settings"])


class SecretStatus(BaseModel):
    name: str
    configured: bool
    source: str | None  # "app" | "env" | None
    used_by: list[str]


class SettingsView(BaseModel):
    stages: list[Stage]
    stage_defaults: dict[str, str]
    providers: list[ProviderInfo]
    secrets: list[SecretStatus]


class SecretValue(BaseModel):
    value: str


def _secrets(request: Request) -> SecretStore:
    return request.app.state.secrets


def _check_secret_name(name: str) -> None:
    if name not in registry.known_secret_names():
        raise HTTPException(404, f"Unknown API key name {name!r}")


def validate_stage_choices(choices: dict[str, str]) -> dict[str, str]:
    """Check a stage → provider mapping; empty values are dropped."""
    clean = {}
    for stage, provider_id in choices.items():
        if not provider_id:
            continue
        if stage not in Stage.__members__:
            raise HTTPException(400, f"Unknown stage {stage!r}")
        info = registry.info(provider_id)
        if info is None:
            raise HTTPException(400, f"Unknown provider {provider_id!r}")
        if stage not in info.stages:
            raise HTTPException(400, f"{info.name} does not handle the {stage} stage")
        clean[stage] = provider_id
    return clean


@router.get("")
def get_settings(session: SessionDep, request: Request) -> SettingsView:
    store = _secrets(request)
    catalog = registry.catalog()
    secrets = [
        SecretStatus(
            name=name,
            configured=store.source(name) is not None,
            source=store.source(name),
            used_by=[p.name for p in catalog if name in (*p.secrets, *p.optional_secrets)],
        )
        for name in sorted(registry.known_secret_names())
    ]
    return SettingsView(
        stages=list(Stage),
        stage_defaults=registry.stage_defaults(session),
        providers=catalog,
        secrets=secrets,
    )


@router.put("/stage-defaults")
def put_stage_defaults(body: dict[str, str], session: SessionDep) -> dict[str, str]:
    return registry.set_stage_defaults(session, validate_stage_choices(body))


@router.put("/secrets/{name}", status_code=204)
def put_secret(name: str, body: SecretValue, request: Request) -> None:
    _check_secret_name(name)
    if not body.value.strip():
        raise HTTPException(400, "Empty key")
    _secrets(request).set(name, body.value.strip())


@router.delete("/secrets/{name}", status_code=204)
def delete_secret(name: str, request: Request) -> None:
    _check_secret_name(name)
    _secrets(request).delete(name)
