# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Virtual network and firewall endpoints."""

from __future__ import annotations

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, status

from app.api.deps import NetworkServiceDep, Pagination, RequestCtx, require
from app.core.permissions import Permission
from app.schemas.common import MessageResponse, PageResponse
from app.schemas.network import (
    FirewallRuleCreate,
    FirewallRuleResponse,
    FirewallRuleUpdate,
    NetworkCreate,
    NetworkDetailResponse,
    NetworkResponse,
    NetworkTopologyResponse,
    NetworkUpdate,
)

router = APIRouter(prefix="/networks", tags=["Networks"])


@router.get(
    "",
    response_model=PageResponse[NetworkResponse],
    summary="List networks",
)
async def list_networks(
    networks: NetworkServiceDep,
    params: Pagination,
    _: Annotated[Any, Depends(require(Permission.NETWORK_READ))],
    lab_id: uuid.UUID | None = None,
    driver: str | None = None,
) -> PageResponse[NetworkResponse]:
    page = await networks.list_networks(params, lab_id=lab_id, driver=driver)
    return PageResponse.from_page(
        page, [NetworkResponse.model_validate(networks.to_dict(n)) for n in page.items]
    )


@router.post(
    "",
    response_model=NetworkResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a network",
    description=(
        "Creates a CyberForge network and, unless `provision=false`, the corresponding Docker "
        "network.\n\n"
        "`internal: true` (the default) produces a network with **no route to the host or the "
        "internet** — the correct posture for malware and offensive-tooling labs. Subnets are "
        "checked for overlap against every existing network."
    ),
)
async def create_network(
    payload: NetworkCreate,
    networks: NetworkServiceDep,
    request_ctx: RequestCtx,
    user: Annotated[Any, Depends(require(Permission.NETWORK_WRITE))],
) -> NetworkResponse:
    network = await networks.create(payload, actor=user, request=request_ctx)
    return NetworkResponse.model_validate(networks.to_dict(network))


@router.get(
    "/topology",
    response_model=NetworkTopologyResponse,
    summary="Network topology graph",
    description=(
        "Nodes and edges for the topology view. Combines declared networks from the database "
        "with live attachments observed from Docker, so a network that exists in only one place "
        "is still visible."
    ),
)
async def topology(
    networks: NetworkServiceDep,
    _: Annotated[Any, Depends(require(Permission.NETWORK_READ))],
    lab_id: uuid.UUID | None = None,
) -> NetworkTopologyResponse:
    return NetworkTopologyResponse.model_validate(await networks.topology(lab_id=lab_id))


@router.get("/{network_id}", response_model=NetworkDetailResponse, summary="Get a network")
async def get_network(
    network_id: uuid.UUID,
    networks: NetworkServiceDep,
    _: Annotated[Any, Depends(require(Permission.NETWORK_READ))],
) -> NetworkDetailResponse:
    network = await networks.get(network_id)
    rules = await networks.list_rules(network.id)
    connected: list[dict[str, Any]] = []
    if network.docker_network_id:
        info = await networks.docker.get_network(network.docker_network_id)
        connected = info.containers if info else []
    return NetworkDetailResponse.model_validate(
        {
            **networks.to_dict(network),
            "firewall_rules": [networks.rule_to_dict(r) for r in rules],
            "connected_containers": connected,
            "options": network.options,
        }
    )


@router.patch("/{network_id}", response_model=NetworkResponse, summary="Update network metadata")
async def update_network(
    network_id: uuid.UUID,
    payload: NetworkUpdate,
    networks: NetworkServiceDep,
    request_ctx: RequestCtx,
    user: Annotated[Any, Depends(require(Permission.NETWORK_WRITE))],
) -> NetworkResponse:
    network = await networks.get(network_id)
    updated = await networks.update(network, payload, actor=user, request=request_ctx)
    return NetworkResponse.model_validate(networks.to_dict(updated))


@router.post(
    "/{network_id}/provision",
    response_model=NetworkResponse,
    summary="Provision a declared network in Docker",
)
async def provision_network(
    network_id: uuid.UUID,
    networks: NetworkServiceDep,
    request_ctx: RequestCtx,
    user: Annotated[Any, Depends(require(Permission.NETWORK_WRITE))],
) -> NetworkResponse:
    network = await networks.get(network_id)
    provisioned = await networks.provision(network, actor=user, request=request_ctx)
    return NetworkResponse.model_validate(networks.to_dict(provisioned))


@router.delete(
    "/{network_id}",
    response_model=MessageResponse,
    summary="Delete a network",
    description="Refuses while containers are still attached unless `force=true`.",
)
async def delete_network(
    network_id: uuid.UUID,
    networks: NetworkServiceDep,
    request_ctx: RequestCtx,
    user: Annotated[Any, Depends(require(Permission.NETWORK_DELETE))],
    force: bool = False,
) -> MessageResponse:
    network = await networks.get(network_id)
    await networks.delete(network, actor=user, force=force, request=request_ctx)
    return MessageResponse(message="Network deleted")


# ================================================================= firewall


@router.get(
    "/{network_id}/rules",
    response_model=list[FirewallRuleResponse],
    summary="List firewall rules",
)
async def list_rules(
    network_id: uuid.UUID,
    networks: NetworkServiceDep,
    _: Annotated[Any, Depends(require(Permission.FIREWALL_READ))],
) -> list[FirewallRuleResponse]:
    network = await networks.get(network_id)
    return [
        FirewallRuleResponse.model_validate(networks.rule_to_dict(rule))
        for rule in await networks.list_rules(network.id)
    ]


@router.get(
    "/{network_id}/rules/effective",
    summary="Effective ruleset",
    description=(
        "The ordered, evaluated ruleset. Each entry reports `enforced`, distinguishing rules "
        "genuinely enforced by Docker network isolation from those recorded as advisory "
        "(ADR-0024) — the API never implies a guarantee it does not make."
    ),
)
async def effective_rules(
    network_id: uuid.UUID,
    networks: NetworkServiceDep,
    _: Annotated[Any, Depends(require(Permission.FIREWALL_READ))],
) -> dict[str, Any]:
    network = await networks.get(network_id)
    return {
        "network_id": str(network.id),
        "network_name": network.name,
        "isolation_level": network.isolation_level,
        "rules": await networks.effective_ruleset(network),
    }


@router.post(
    "/{network_id}/rules",
    response_model=FirewallRuleResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Add a firewall rule",
)
async def add_rule(
    network_id: uuid.UUID,
    payload: FirewallRuleCreate,
    networks: NetworkServiceDep,
    request_ctx: RequestCtx,
    user: Annotated[Any, Depends(require(Permission.FIREWALL_WRITE))],
) -> FirewallRuleResponse:
    network = await networks.get(network_id)
    rule = await networks.add_rule(network, payload, actor=user, request=request_ctx)
    return FirewallRuleResponse.model_validate(networks.rule_to_dict(rule))


@router.patch(
    "/{network_id}/rules/{rule_id}",
    response_model=FirewallRuleResponse,
    summary="Update a firewall rule",
)
async def update_rule(
    network_id: uuid.UUID,
    rule_id: uuid.UUID,
    payload: FirewallRuleUpdate,
    networks: NetworkServiceDep,
    user: Annotated[Any, Depends(require(Permission.FIREWALL_WRITE))],
) -> FirewallRuleResponse:
    network = await networks.get(network_id)
    rule = await networks.update_rule(network, rule_id, payload, actor=user)
    return FirewallRuleResponse.model_validate(networks.rule_to_dict(rule))


@router.delete(
    "/{network_id}/rules/{rule_id}",
    response_model=MessageResponse,
    summary="Delete a firewall rule",
)
async def delete_rule(
    network_id: uuid.UUID,
    rule_id: uuid.UUID,
    networks: NetworkServiceDep,
    _: Annotated[Any, Depends(require(Permission.FIREWALL_WRITE))],
) -> MessageResponse:
    network = await networks.get(network_id)
    await networks.delete_rule(network, rule_id)
    return MessageResponse(message="Firewall rule deleted")
