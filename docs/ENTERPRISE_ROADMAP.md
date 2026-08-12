# CyberForge — Enterprise Roadmap

A decision menu. Every item is numbered so you can reply with the numbers you
want built.

**Where we are:** v1 is ~80% complete as a *local-first, single-operator*
platform. It runs on one machine, requires only PostgreSQL, and deliberately has
no AI, no tenancy and no HA.

**Effort key:** `S` <1 day · `M` 1–3 days · `L` 1–2 weeks · `XL` 3+ weeks ·
`XXL` architectural, 1–3 months.

**Impact key:** 🔴 blocking · 🟠 high · 🟡 medium · ⚪ nice-to-have

---

## 0. The decision that shapes everything else

Before picking features, pick a shape. Most items below change meaning depending
on this answer.

**0.1 — Which product are you building?**

| Shape | Means | Consequence |
| --- | --- | --- |
| **A. Local-first, hardened** | One machine, one team, better security and polish | Skip §3 tenancy, §5 HA. Do §1, §2, §4, §7, §9. ~2 months |
| **B. Team server** | One deployment, many users, shared labs, SSO | Add §2 identity, §3 quotas/orgs, parts of §5. ~4 months |
| **C. True enterprise SaaS/on-prem** | Multi-tenant, HA, compliance, SLAs | Everything. Tenancy is a rewrite touching every query. ~8–12 months |

**My recommendation: B.** It captures ~80% of enterprise value for ~35% of the
cost. Full multi-tenancy (item 21) is the single most expensive item on this
list and is only justified if you are selling to separate customers who must not
see each other's data.

---

## 1. Finish what v1 started 🔴

These are known gaps and one real bug. Nothing else should ship before them.

1. **Fix the published-port trap** `S` 🔴 — Auto-created lab networks are always
   `internal: true`, where published ports are silently unreachable (verified
   against real Docker). The API accepts the mapping, the lab reports `running`,
   and nothing works. Add a routed-network declaration to the lab spec and honour
   it in `lab_lifecycle.py:208`. *This is a correctness bug, not a feature.*

2. **UI lab service editor** `M` 🔴 — Add/edit/remove services, ports, volumes,
   env and limits from the browser. Today creating a lab in the UI yields an
   empty lab you cannot start. The API is complete; this is pure frontend.

3. **Interactive container shell** `L` 🔴 — WebSocket exec with xterm.js, session
   recording to the audit trail, idle timeout, admin gate. Currently you must
   drop to `docker exec` in your own terminal, which defeats the point of a lab
   platform.

4. **Volume-content snapshots** `L` 🟠 — Stream `tar` per volume into object
   storage with per-volume checksums; incremental support; size guards. Today
   snapshots capture definitions only (honestly declared, but limiting).

5. **Auto-sleep scheduler** `M` 🟠 — Act on `auto_sleep_minutes`. The field, the
   UI and the repository query exist; nothing enforces it. Opt-in periodic task.

6. **API-key authentication** `S` 🟠 — Keys can be created but not used to
   authenticate. Wire the existing model into the auth dependency.

7. **Real-time updates (WebSocket/SSE)** `M` 🟠 — Push lifecycle progress,
   container state and notifications. Removes most polling and makes long
   operations feel responsive.

8. **Lab visual designer** `L` 🟡 — Drag-and-drop services and networks onto a
   canvas; generate the lab spec. Depends on 2.

9. **Bulk operations** `S` 🟡 — Multi-select labs/containers for
   start/stop/sleep/delete. Currently one at a time.

10. **E2E browser tests** `M` 🟠 — Playwright over login, lab create/start/stop,
    snapshot, plugin install. Today nothing proves the SPA and API work together
    in a browser.

---

## 2. Identity & access management 🟠

The single biggest "is this enterprise?" signal.

11. **OIDC / OAuth2 SSO** `L` 🔴 — Okta, Entra ID, Google, Keycloak. Auth-code +
    PKCE, JIT user provisioning, role mapping from claims. The `AuthProvider`
    plugin capability is already declared but unimplemented.

12. **SAML 2.0** `L` 🟠 — Still mandatory in many procurement checklists.
    Consider only if a specific customer demands it; OIDC covers most cases.

13. **LDAP / Active Directory** `M` 🟠 — Bind auth plus group→role sync. Common
    in on-prem security teams.

14. **SCIM 2.0 provisioning** `L` 🟡 — Automatic user create/update/deactivate
    from the IdP. Matters at 200+ users; overkill below that.

15. **MFA (TOTP)** `M` 🔴 — Enrolment, verification, recovery codes, per-role
    enforcement policy. Table stakes for a security product.

16. **WebAuthn / passkeys** `M` 🟡 — Phishing-resistant. Increasingly expected
    from security vendors specifically.

17. **Session policy engine** `S` 🟠 — Configurable idle timeout, absolute
    lifetime, concurrent-session limits, forced re-auth for sensitive actions.

18. **Just-in-time privilege elevation** `M` 🟡 — Temporary role escalation with
    an expiry, reason and approval. Removes standing admin.

19. **Break-glass account** `S` 🟠 — Sealed emergency credential, heavily audited,
    alert on use. Required by most security reviews.

20. **Service accounts** `M` 🟡 — Non-human identities for automation, scoped and
    separate from user accounts. Depends on 6.

---

## 3. Multi-tenancy & governance

21. **Organisations / tenants** `XXL` 🟠 — A `tenant_id` on every table, enforced
    at the repository layer, with row-level security in PostgreSQL as a
    backstop. **This is the most expensive item on the list.** It touches every
    model, query, test and endpoint. Only do it if separate customers must share
    one deployment. *Prerequisite for 22–24.*

22. **Teams / projects within a tenant** `L` 🟠 — Group users, share labs at team
    scope, team-owned resources. Achievable without full tenancy — a lighter
    version of 21 and a good middle ground.

23. **Resource quotas** `M` 🟠 — Per user/team/tenant caps on labs, memory, CPU,
    storage, concurrent running labs. Enforced at lab start. `labs.max_per_user`
    already exists as an unenforced setting.

24. **Chargeback / showback reporting** `M` 🟡 — Resource-hours by team, exported
    to CSV. Needed wherever a platform team bills internally.

25. **Custom roles** `M` 🟠 — Define roles from the permission catalogue in the
    UI rather than in code. The permission model already supports it; the matrix
    is currently a code constant.

26. **Resource-level ACLs** `L` 🟡 — Share a specific lab with specific users or
    teams, read vs write. Today visibility is private/shared/public only.

27. **Approval workflows** `L` ⚪ — Require sign-off for privileged actions
    (privileged containers, routed networks, prune).

28. **Policy engine (OPA/Rego)** `L` ⚪ — Externalised policy for "no privileged
    containers in production", "labs must have a memory limit". Powerful, and
    heavy; only worth it with a real compliance driver.

---

## 4. Security hardening 🔴

Most valuable per unit of effort, given this is a security product.

29. **Secrets management** `L` 🟠 — HashiCorp Vault / AWS Secrets Manager /
    Azure Key Vault backends behind an interface, replacing env-var secrets.
    Includes rotation.

30. **Encryption at rest** `M` 🟠 — Application-level encryption for sensitive
    columns (lab configs may hold credentials), plus documented disk-encryption
    guidance.

31. **Container image scanning** `M` 🔴 — Trivy/Grype on lab images before start;
    block or warn on CVE severity. A security lab platform running unscanned
    images is an awkward look.

32. **SBOM generation** `S` 🟠 — CycloneDX/SPDX for CyberForge itself, published
    per release. Increasingly a procurement requirement.

33. **Plugin sandboxing** `XL` 🟠 — Today plugins are trusted code with no
    isolation (documented honestly). Real isolation means a subprocess or WASM
    boundary with a serialised RPC API — effectively a different plugin
    architecture.

34. **Plugin signing & verification** `M` 🟠 — Signed manifests, publisher trust,
    refuse unsigned in strict mode. Much cheaper than 33 and covers the common
    threat.

35. **Egress control per lab** `M` 🔴 — Allow-list outbound destinations for labs
    that need internet. Currently binary: fully isolated or fully routed.

36. **Real firewall enforcement** `L` 🟠 — Rules on routed networks are
    `advisory` today. Needs an iptables/nftables sidecar (Linux) or per-service
    network policies. Must keep the `enforcement` field honest per platform.

37. **Rootless Docker / Podman support** `L` 🟠 — Removes the root-equivalent
    socket exposure, which is the platform's largest inherent risk.

38. **gVisor / Kata containers** `L` 🟡 — Kernel-level isolation for genuine
    malware detonation. Today the docs correctly say to use a VM instead.

39. **Audit log immutability (WORM)** `M` 🟠 — Append-only storage with hash
    chaining, so tampering is detectable. Required for several compliance
    regimes.

40. **Security headers & CSP tightening** `S` 🟡 — Remove `unsafe-inline` for
    styles, add nonces, SRI on assets.

41. **Automated dependency & CVE scanning** `S` 🟠 — Dependabot/Renovate plus
    `pip-audit` and `npm audit` gates in CI.

42. **Penetration test & remediation** `L` 🟠 — External assessment. Expect
    findings around the Docker socket, plugin loading and container exec.

---

## 5. Scale, HA & reliability

43. **Background job system** `L` 🔴 — Celery/Dramatiq/arq with Redis. Lab
    provisioning, snapshots, reports and image pulls currently run inline in the
    request. **This is the main scalability blocker** and a prerequisite for
    44, 45 and much of §7.

44. **Job retries, dead-letter queue, idempotency** `M` 🟠 — Depends on 43.
    Failed provisioning should retry with backoff, not strand a lab in `error`.

45. **Multi-host Docker** `XL` 🟠 — Manage engines across several machines, with
    scheduling, placement and network federation. The adapter is already an
    interface; scheduling is the new problem.

46. **Kubernetes backend** `XXL` 🟡 — Labs as pods/namespaces instead of
    containers. A second orchestration backend behind the existing adapter — a
    large but well-bounded project.

47. **Horizontal backend scaling** `M` 🟠 — Multi-replica requires: Redis
    mandatory (in-memory rate limiting is per-process), migrations moved to a
    one-shot job, and sticky-free sessions. Mostly already true; needs
    verification and documentation.

48. **Database read replicas** `M` 🟡 — Route reads to replicas. The repository
    layer is the natural seam.

49. **Connection pooling (PgBouncer)** `S` 🟡 — Already compatible
    (`statement_cache_size=0` is set). Needs deployment docs.

50. **Graceful shutdown & draining** `S` 🟠 — Finish in-flight requests, checkpoint
    running jobs. Depends on 43.

51. **Circuit breakers** `M` 🟡 — Stop hammering a failing Docker engine or
    storage backend; fail fast with a clear message.

52. **Automated backup & restore** `M` 🔴 — Scheduled PostgreSQL + object-store
    backups, retention, **and verified restore drills**. Documented today but
    entirely manual.

53. **Disaster recovery runbook** `S` 🟠 — RTO/RPO targets, tested procedures.
    Auditors ask for this specifically.

54. **Zero-downtime upgrades** `M` 🟡 — Rolling deploys with backward-compatible
    migrations and a documented expand/contract pattern.

---

## 6. Observability & operations

55. **Distributed tracing (OpenTelemetry)** `M` 🟠 — Spans across API → service →
    database → Docker. The single highest-value observability addition;
    correlates with the request id already threaded through logs.

56. **SLO definition & error budgets** `S` 🟡 — Availability and latency targets
    with burn-rate alerts.

57. **Alertmanager integration** `S` 🟠 — Rules exist but nothing routes them.
    Add email/Slack/PagerDuty routing.

58. **Log retention & export** `M` 🟡 — Configurable retention, S3 archival,
    SIEM-ready export.

59. **Diagnostics bundle** `S` 🟠 — One command collecting versions, config
    (redacted), health, recent logs and metrics for support. Enormously reduces
    support round-trips.

60. **Per-lab cost/resource attribution** `M` 🟡 — CPU-hours and memory-hours per
    lab, feeding 24.

61. **Frontend error tracking** `S` 🟡 — Self-hosted Sentry (GlitchTip). Must stay
    opt-in — the product promises no telemetry.

62. **Real user monitoring** `S` ⚪ — Core Web Vitals, self-hosted.

63. **Admin diagnostics UI** `M` 🟡 — Surface config, feature flags, queue depth,
    slow queries and plugin state in the browser.

64. **Structured audit export** `M` 🟠 — Streaming export to SIEM (Splunk, Elastic,
    Sentinel) in CEF/JSON.

65. **Health dashboard for dependencies** `S` 🟡 — Historical uptime per
    dependency, not just current state.

66. **Feature flags** `M` 🟡 — Runtime toggles for gradual rollout. Partially
    exists as `system_settings`.

---

## 7. Lab platform depth 🟠

This is the product differentiator. Everything above is table stakes; this is
what makes CyberForge worth choosing.

67. **Parameterised templates** `M` 🟠 — Prompt for variables at instantiation
    (target IP, difficulty, flag value) and substitute into the spec.

68. **Cohorts & assignments** `L` 🟠 — Assign a lab to a group with a due date;
    each member gets their own instance. The core of instructor-led use.

69. **Progress tracking & scoring** `L` 🟠 — Flags, checkpoints, automated
    verification, per-user completion. Turns a lab platform into a training
    platform.

70. **Flag submission & validation** `M` 🟠 — CTF-style, with per-instance flag
    randomisation so answers cannot be shared.

71. **Guided walkthroughs** `M` 🟡 — Step-by-step instructions alongside the lab,
    with hints and progressive disclosure.

72. **Lab time limits & reservations** `M` 🟡 — Booked slots, auto-teardown,
    queueing when capacity is short.

73. **Scheduled snapshots with retention** `M` 🟡 — Automatic capture on a
    schedule with a retention policy. Depends on 4 and 43.

74. **Lab composition / dependencies** `L` ⚪ — Compose larger scenarios from
    smaller labs; shared services across labs.

75. **Content packs** `L` 🟠 — Distributable bundles of templates, walkthroughs
    and assets, versioned and signed. The delivery mechanism for real content.

76. **Public plugin/content registry** `XL` 🟡 — Hosted catalogue with signing and
    versioning. Contradicts local-first unless kept strictly opt-in.

77. **Lab cloning at scale** `M` 🟡 — Instantiate 30 copies for a class in one
    action, with resource pre-checks. Depends on 43.

78. **Traffic capture (pcap)** `M` 🟠 — Per-lab packet capture, downloadable.
    Extremely valuable for network and forensics labs.

79. **Network condition simulation** `M` 🟡 — Latency, jitter, packet loss via
    `tc`. Makes network labs realistic.

80. **Lab reset to clean state** `S` 🟠 — One click back to the initial snapshot.
    Currently requires stop → restore → start. Depends on 4.

---

## 8. Networking

81. **Routed-network declaration in the lab spec** `S` 🔴 — See item 1. Listed
    separately because it is also the foundation for 82–84.

82. **Per-lab DNS** `M` 🟡 — Resolvable service names and custom zones inside a
    lab, so scenarios can use realistic hostnames.

83. **VPN access to labs (WireGuard)** `L` 🟠 — Connect to an isolated lab
    network from your own machine with your own tools. This is how professionals
    actually want to work, and it removes much of the need for item 3.

84. **Port-forward / tunnel UI** `M` 🟠 — Expose a single lab port to localhost
    on demand, without permanently routing the network. A safer, more granular
    alternative to publishing ports.

85. **IPv6 support** `M` ⚪ — Model and validation support it; provisioning is
    untested.

86. **Bandwidth limits per lab** `S` ⚪ — Prevent one lab saturating the host.

87. **Network topology import/export** `S` ⚪ — Round-trip topologies as
    portable diagrams.

88. **Multi-network routing scenarios** `M` 🟡 — Router containers, static routes,
    realistic segmented enterprise topologies.

---

## 9. UX & product polish

89. **Terminal in the browser** `L` 🔴 — Same work as item 3, listed here because
    it is the most-felt UX gap.

90. **Lab detail: live resource charts** `M` 🟡 — Per-container CPU/memory over
    time. Depends on 7.

91. **Notification preferences** `S` 🟡 — Per-category, per-channel opt-in.

92. **Saved searches & filters** `S` ⚪ — Persist common lab filters.

93. **Onboarding tour** `M` 🟡 — First-run guidance. Meaningfully reduces
    time-to-first-lab.

94. **Keyboard shortcuts beyond ⌘K** `S` ⚪ — Power-user navigation.

95. **Accessibility audit (WCAG 2.2 AA)** `M` 🟠 — Primitives were built with
    a11y in mind, but nothing has been formally audited. Often a procurement
    requirement.

96. **Internationalisation** `L` ⚪ — i18n scaffolding plus one additional
    language.

97. **Responsive/mobile review** `S` ⚪ — Layouts are responsive; not tested on
    real devices.

98. **Print/PDF report styling** `S` 🟡 — HTML reports print well; a dedicated
    PDF renderer would close the loop.

---

## 10. Engineering quality

99. **CI/CD pipeline** `S` 🔴 — The gates exist (`scripts/verify.sh`); they need a
    workflow file, a PostgreSQL service so `alembic check` runs, and branch
    protection. **Cheapest high-impact item on this list.**

100. **Frontend test coverage** `M` 🟠 — 54 tests today versus 335 on the
     backend, and none covering pages. The weakest part of the test suite.

101. **Load & soak testing** `M` 🟠 — k6/Locust against the API; establish
     capacity numbers instead of guessing.

102. **Contract testing** `M` 🟡 — Schemathesis against the OpenAPI schema to
     catch drift between docs and behaviour.

103. **Mutation testing** `S` ⚪ — `mutmut` on the state machine and permission
     matrix to prove the tests actually bite.

104. **Chaos testing** `M` 🟡 — Kill PostgreSQL/Redis/Docker mid-operation and
     assert graceful degradation. The fallbacks are unit-tested but never
     exercised under real failure.

105. **API versioning strategy** `S` 🟠 — `/api/v1` exists; there is no documented
     deprecation policy or `v2` path.

106. **Generated API clients** `M` 🟡 — TypeScript and Python clients from the
     OpenAPI schema, published per release.

107. **Changelog & release automation** `S` 🟠 — Conventional commits →
     changelog → tagged releases → published images.

108. **Performance budgets in CI** `S` 🟡 — Fail the build on bundle-size or
     query-count regressions.

---

## 11. Integrations

109. **Webhooks** `M` 🟠 — Outbound events (lab started, snapshot created, policy
     violated) with signing and retry. The most-requested integration primitive.

110. **Slack / Teams notifications** `S` 🟡 — Depends on 109.

111. **Ticketing (Jira/ServiceNow)** `M` ⚪ — Raise a ticket from a finding.

112. **CI integration** `M` 🟡 — Spin a lab in a pipeline, run tests, tear down.
     GitHub Actions and GitLab CI templates.

113. **Terraform provider** `L` 🟡 — Manage labs as infrastructure-as-code.
     Strong signal to platform teams.

114. **Ansible collection** `M` ⚪ — Alternative IaC path.

115. **Git-backed lab definitions** `L` 🟠 — Sync labs from a Git repository;
     review lab changes as pull requests. Very natural for this audience.

116. **Export to Docker Compose** `S` 🟡 — Emit a `compose.yml` from a lab, so
     labs are portable off-platform.

---

## 12. AI — v2 only

The seam is designed (ADR-0018): Protocols exist, nothing is implemented, and
the UI hides AI entirely while `enabled: false`.

117. **Ollama provider** `M` 🟠 — Local inference. A local-first platform must not
     default to sending lab data to a third party.
118. **Embeddings + pgvector** `M` 🟠 — PostgreSQL is already a hard dependency;
     adding a second datastore is not justified.
119. **RAG over lab content** `L` 🟠 — Answers grounded in your own notes, reports
     and documentation, with citations. Depends on 117, 118.
120. **Lab assistant** `L` 🟡 — Conversational help scoped to the current lab.
121. **Agents** `XL` 🟡 — Multi-step tasks against the API, running with a
     *scoped subset* of the caller's permissions, every tool call audited.
122. **Report summarisation** `M` 🟡 — Condense long logs and audit trails.

---

## If you only pick ten

Ordered for compounding value — each unblocks or amplifies the next.

| # | Item | Why first |
| --- | --- | --- |
| 1 | **1** — Fix the port trap | It is a bug, and it silently breaks labs |
| 2 | **99** — CI/CD pipeline | Half a day; protects everything after it |
| 3 | **2** — UI service editor | Makes the product self-serve |
| 4 | **3 / 89** — Browser terminal | The most-felt gap in daily use |
| 5 | **43** — Background jobs | Unblocks scale, snapshots, bulk ops, scheduling |
| 6 | **11** — OIDC SSO | The single biggest enterprise signal |
| 7 | **15** — MFA | Table stakes for a security product |
| 8 | **4** — Volume snapshots | Closes the most-cited functional limitation |
| 9 | **31** — Image scanning | Credibility: a security tool must scan what it runs |
| 10 | **52** — Automated backup + verified restore | The thing you regret not having |

That set is roughly **6–8 weeks** and takes CyberForge from "impressive
prototype" to "deployable in a team".

Deliberately excluded: multi-tenancy (21) and Kubernetes (46). Both are large,
both are reversible decisions to defer, and neither is needed until a customer
requires them.

---

## Reply with numbers

Tell me which items you want — e.g. *"1, 2, 3, 43, 99"* — and I will build them
in dependency order. If you would rather start from the shape question (0.1),
answer that and I will propose the matching set.
