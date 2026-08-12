# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""The vulnerable-target catalog, template discovery and ATT&CK coverage.

The catalog is a **public interface**: external documentation links a template
by slug and instantiates it. So the tests here are mostly about contracts that
must not drift — the slugs themselves, the isolation posture, and the fact that
every catalog spec is something the ordinary `POST /labs` schema accepts.

That last one matters more than it looks. A template is only data until someone
instantiates it; a typo in a spec surfaces as a 422 in front of a learner rather
than as a failure here, unless something validates every shipped spec up front.
"""

from __future__ import annotations

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.catalog import CATALOG_TEMPLATES
from app.db.seed import _ensure_templates
from app.schemas.lab import LabCreate, LabTemplateCreate, SuccessCheck

#: Per-test, not module-wide: most of the checks below are pure data and a
#: blanket mark makes pytest-asyncio warn on every one.
asyncio = pytest.mark.asyncio


@pytest.fixture
async def seeded(session: AsyncSession) -> None:
    """Install the built-in templates into the test database.

    The suite's fixtures create schema but never run `bootstrap`, so templates
    do not exist unless a test asks for them. Seeding here rather than globally
    keeps the rest of the suite free of a hundred rows it does not use.
    """
    await _ensure_templates(session)
    await session.commit()


#: Slugs external content is allowed to depend on. Changing one is a breaking
#: change for anything that links it, which is the whole point of listing them
#: here rather than deriving them from the catalog.
PUBLISHED_SLUGS = {
    "player/kali",
    "web/dvwa",
    "web/juice-shop",
    "web/webgoat",
    "web/bwapp",
    "network/metasploitable2",
}


def test_the_published_slugs_are_all_present() -> None:
    assert {entry["slug"] for entry in CATALOG_TEMPLATES} == PUBLISHED_SLUGS


@pytest.mark.parametrize("entry", CATALOG_TEMPLATES, ids=lambda e: str(e["slug"]))
def test_every_catalog_spec_is_a_valid_lab(entry: dict) -> None:
    """Each spec must validate through the same schema `POST /labs` uses.

    Without this, a bad spec ships and fails in front of whoever instantiates it.
    """
    spec = dict(entry["spec"])
    # `instantiate_template` moves these into `config` before validating,
    # because `LabCreate` forbids unknown keys.
    spec.pop("brief_markdown", None)
    spec.pop("success_check", None)

    lab = LabCreate.model_validate(spec)
    assert lab.services, f"{entry['slug']} has no services"


@pytest.mark.parametrize("entry", CATALOG_TEMPLATES, ids=lambda e: str(e["slug"]))
def test_every_declared_check_is_coherent(entry: dict) -> None:
    check = entry["spec"].get("success_check")
    if check is None:
        return
    parsed = SuccessCheck.model_validate(check)
    services = {s["name"] for s in entry["spec"]["services"]}
    assert parsed.service in services, f"{entry['slug']} checks an undefined service"


@pytest.mark.parametrize("entry", CATALOG_TEMPLATES, ids=lambda e: str(e["slug"]))
def test_every_catalog_network_is_isolated(entry: dict) -> None:
    """A deliberately vulnerable target must not be routed to the host by default.

    Several of these are trivially exploitable — exposing one is a decision the
    person running it makes, never one the catalog makes for them.
    """
    for network in entry["spec"].get("networks_spec", []):
        assert network["internal"] is True, f"{entry['slug']} ships a routed network"

    for service in entry["spec"]["services"]:
        for port in service.get("ports", []):
            assert port.get("host") is None, f"{entry['slug']} publishes a host port"


@pytest.mark.parametrize("entry", CATALOG_TEMPLATES, ids=lambda e: str(e["slug"]))
def test_no_catalog_service_is_privileged(entry: dict) -> None:
    for service in entry["spec"]["services"]:
        capabilities = service.get("capabilities", {})
        assert capabilities.get("privileged") is not True, f"{entry['slug']} runs privileged"


@pytest.mark.parametrize("entry", CATALOG_TEMPLATES, ids=lambda e: str(e["slug"]))
def test_attack_ids_are_ids_not_names(entry: dict) -> None:
    """Technique names drift between ATT&CK versions; ids do not."""
    LabTemplateCreate.model_validate(
        {"name": entry["name"], "attack": entry.get("attack", []), "tags": entry.get("tags", [])}
    )


def test_an_attack_name_is_rejected() -> None:
    """Guards the rule above — a name must not be silently accepted as an id."""
    with pytest.raises(ValueError, match="ATT&CK"):
        LabTemplateCreate.model_validate(
            {"name": "x", "attack": ["Exploit Public-Facing Application"]}
        )


# --------------------------------------------------------------- discovery


@asyncio
async def test_the_catalog_is_seeded_and_listable(seeded: None, auth_client: AsyncClient) -> None:
    response = await auth_client.get("/api/v1/labs/templates?size=100")

    assert response.status_code == 200
    slugs = {item["slug"] for item in response.json()["items"]}
    assert PUBLISHED_SLUGS <= slugs


@asyncio
async def test_filtering_by_tag(seeded: None, auth_client: AsyncClient) -> None:
    response = await auth_client.get("/api/v1/labs/templates?tag=dvwa&size=100")

    assert response.status_code == 200
    slugs = {item["slug"] for item in response.json()["items"]}
    assert slugs == {"web/dvwa"}


@asyncio
async def test_filtering_by_attack_technique(seeded: None, auth_client: AsyncClient) -> None:
    response = await auth_client.get("/api/v1/labs/templates?attack=T1190&size=100")

    assert response.status_code == 200
    slugs = {item["slug"] for item in response.json()["items"]}
    assert "web/dvwa" in slugs
    assert "player/kali" not in slugs, "the attacker box exercises no technique of its own"


@asyncio
async def test_attack_filtering_is_exact(seeded: None, auth_client: AsyncClient) -> None:
    """A prefix must not match. `T119` is not `T1190`."""
    response = await auth_client.get("/api/v1/labs/templates?attack=T119&size=100")

    assert response.status_code == 200
    assert response.json()["items"] == []


@asyncio
async def test_filtering_by_difficulty(seeded: None, auth_client: AsyncClient) -> None:
    response = await auth_client.get("/api/v1/labs/templates?difficulty=intermediate&size=100")

    assert response.status_code == 200
    difficulties = {item["difficulty"] for item in response.json()["items"]}
    assert difficulties <= {"intermediate"}


@asyncio
async def test_free_text_search(seeded: None, auth_client: AsyncClient) -> None:
    response = await auth_client.get("/api/v1/labs/templates?q=juice&size=100")

    assert response.status_code == 200
    assert {i["slug"] for i in response.json()["items"]} == {"web/juice-shop"}


@asyncio
async def test_attack_coverage(seeded: None, auth_client: AsyncClient) -> None:
    response = await auth_client.get("/api/v1/labs/templates/attack-coverage")

    assert response.status_code == 200, response.text
    body = response.json()
    ids = {entry["technique_id"] for entry in body["techniques"]}
    assert "T1190" in ids
    assert body["templates_tagged"] >= 5

    exploitation = next(e for e in body["techniques"] if e["technique_id"] == "T1190")
    assert exploitation["count"] == len(exploitation["templates"])


@asyncio
async def test_coverage_is_declared_before_the_parameterised_route(
    seeded: None, auth_client: AsyncClient
) -> None:
    """`/templates/attack-coverage` must not be read as a template id.

    Ordering-dependent, and a silent 404 would be the symptom, so it is worth
    asserting rather than assuming.
    """
    response = await auth_client.get("/api/v1/labs/templates/attack-coverage")

    assert response.status_code == 200
    assert "techniques" in response.json()


# ------------------------------------------------------------ instantiation


@asyncio
async def test_instantiating_a_catalog_template_carries_the_brief(
    seeded: None, auth_client: AsyncClient
) -> None:
    """The brief and the check must survive into the lab.

    They live at the top of a template spec, but `LabCreate` forbids unknown
    keys — so they are moved into `config` on the way through. If that stopped
    happening, every guided lab would silently become an ordinary one.
    """
    listing = await auth_client.get("/api/v1/labs/templates?q=dvwa&size=10")
    template = next(t for t in listing.json()["items"] if t["slug"] == "web/dvwa")

    created = await auth_client.post(
        f"/api/v1/labs/templates/{template['id']}/instantiate",
        json={"name": "DVWA brief probe"},
    )

    assert created.status_code in (200, 201), created.text
    config = created.json()["config"]
    assert "brief_markdown" in config
    assert config["success_check"]["type"] == "http"
