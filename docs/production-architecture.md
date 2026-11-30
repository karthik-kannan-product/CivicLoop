# CivicLoop production architecture

**Evidence checked November 29, 2026.** The public one-pager was deployed at application revision `61a76ff` from PR [#20](https://github.com/karthik-kannan-product/CivicLoop/pull/20). An independent postcheck verified the exact image, 11 healthy or running services, signed Hermes startup, and restored owner Hermes admission. Both live connector write gates are disabled. Public readiness reported PostgreSQL and Valkey ready. [One-pager deployment](https://github.com/karthik-kannan-product/CivicLoop/actions/runs/46333969093) · [Public readiness](https://civicloop.karthikkannan.ca/api/v1/health/ready)

The customer registration and approval journey was exercised in production during the preceding PR [#19](https://github.com/karthik-kannan-product/CivicLoop/pull/19) release. The one-pager release changed public copy and presentation. Live checks confirmed the homepage, demo entry points, readiness, and the published architecture link.

## What people can do

| Entry point | Production capability |
| --- | --- |
| [Public site](https://civicloop.karthikkannan.ca/) | Product information, the [LaunchLoop press release and FAQ](https://civicloop.karthikkannan.ca/press), demo registration, customer sign-in, and the owner sign-in gateway. |
| [Registered demo](https://civicloop.karthikkannan.ca/register) | Each account gets its own fictional event. Customers can resolve missing facts, generate and review a campaign, take the simulated reviewer role, and retrieve a saved approval receipt. Campaign specialists are simulated. |
| [Owner workspace](https://civicloop.karthikkannan.ca/sandbox) | Events, Emails, Hermes, Monitoring, and Evaluations for authorized owners. The verified synthetic Hermes run produced one proposal and three pending draft intents. The owner monitoring and evaluation surfaces expose run and trace evidence. |
| [Owner administration](https://civicloop.karthikkannan.ca/admin/integrations) | Owner identity, MFA, integration administration, and bounded operations. The historical pilot verified unpublished Eventbrite draft readback and unscheduled Iterable drafts. Live connector writes are disabled in the current release. |
| [GitHub Pages demo](https://karthik-kannan-product.github.io/CivicLoop/) | Browser-local fallback with sample data and no production account or provider connection. |

Membership, engagement, sponsor management, and reporting are future workflows. Kubernetes is described in the historical design. The current installation runs on Vultr with Docker Compose.

## How the system fits together

```mermaid
flowchart LR
    Customer["Demo customer or authorized owner"] --> Edge["Caddy HTTPS"]
    Edge --> Web["Django API and React UI"]
    Web --> DB["PostgreSQL"]
    Web --> Queue["Valkey"]
    Schedule["Celery scheduler"] --> Queue
    Queue --> Worker["Celery worker"]
    Worker --> DB
    Worker --> Adapter["Hermes adapter and transport"]
    Adapter --> Hermes["Self-hosted Hermes"]
    Hermes --> Gateway["LiteLLM model gateway"]
    Hermes --> Broker["Scoped CivicLoop MCP broker"]
    Worker --> Trace["Arize Phoenix"]
    Worker --> Checks["Provider policy, owner approval and write gates"]
    Checks -. "Current live writes disabled" .-> Providers["Eventbrite and Iterable"]
```

- **Workflow state.** LaunchLoop owns event revisions, policy checks, campaign packages, decisions, and receipts. PostgreSQL holds durable state. Valkey supports the queue, with Celery worker and scheduler processes handling asynchronous work.
- **Identity and approval.** A registered demo account is scoped to its own sample workflow. Owner controls require owner authentication and MFA. Provider writes require the applicable gate and explicit approval of the exact pending operation. A Hermes proposal supplies reviewable content.
- **Agent runtime.** The scoped Hermes image works through a CivicLoop adapter and authenticated transport. The MCP broker exposes bounded tools. LiteLLM centralizes model routing and usage accounting. Deployments bind the derived Hermes and application images by digest.
- **Observability.** CivicLoop stores workflow and agent evidence. OpenTelemetry and OpenInference carry bounded trace data to Arize Phoenix. The application exposes approved summaries and evaluations to owners. Access to raw operational tooling remains restricted.
- **Delivery.** The public app repository owns the source, schemas, tests, images, and application workflow. Private operations owns the production overlay and release configuration. GitHub Actions promotes a staged immutable image to Vultr through a protected environment. The release record ties the reviewed source to the runtime image and postcheck.

## Release inputs

| Component | Production version or build input | Version evidence |
| --- | --- | --- |
| Python and web stack | Python 3.14.7, Django 5.2.17, Gunicorn 23.0.0 | Application Dockerfile and lockfile at the deployed revision. |
| Background jobs and telemetry | Celery 5.6.3, psycopg 3.3.4, OpenTelemetry SDK 1.45.2 | Application lockfile at the deployed revision. |
| Frontend | React 19.2.8, Vite 8.3.5, Node 22.23.0 build image | Application manifests and Dockerfile at the deployed revision. Node builds the frontend assets. |
| Hermes | Base image `v2026.9.11` | Scoped Dockerfile. Production uses a separately pinned derived image. |
| Phoenix and LiteLLM | Phoenix 20.4.0, LiteLLM 1.100.1 | Running Vultr container image references. |
| PostgreSQL and Valkey | PostgreSQL 17.5, Valkey 8.1.9 | Executable versions inside the running containers. Base Compose defaults to PostgreSQL 17.10 and the Valkey 8.1 image line. |
| HTTPS and host infrastructure | Caddy 2.11.4, Docker Engine 29.7.2, Docker Compose 5.4.0 on Vultr | Host executable versions. |

## Documentation index

- Product direction and historical design. [Vision](civicloop-vision.md) · [V1 design](2026-07-30-civicloop-v1-architecture-design.md)
- Workflow, contracts, and release boundaries. [LaunchLoop implementation](launchloop-implementation-guide.md) · [API contracts](api-contracts.md) · [Architecture decisions](adr/) · [Repository boundary](repository-boundary.md) · [Vultr runbook](development-to-vultr-runbook.md)
- Identity and integrations. [Owner MFA](admin-security.md) · [Integration administration](integrations-administration.md) · [Owner draft flow](owner-live-draft-flow.md) · [Eventbrite](eventbrite-live-read-pilot.md) · [Iterable](iterable-marketing-drafts.md) · [Pilot acceptance](2026-10-09-live-provider-demo-acceptance.md)
- Agent tooling and monitoring. [MCP broker](mcp-broker.md) · [Observability policy](observability.md)
- Product narrative method. The homepage uses the customer problem, experience, and benefit from Amazon’s Working Backwards press release, with a short customer FAQ. [Amazon’s PR/FAQ guidance](https://www.aboutamazon.com/news/workplace/an-insider-look-at-amazons-culture-and-processes) · [AWS authoring guide](https://docs.aws.amazon.com/prescriptive-guidance/latest/oca-framework-align-leaders/business-case.html)
