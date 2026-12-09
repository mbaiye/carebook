# Platform conventions

The platform team's standards for Carebook. **Give this file to your AI assistant with every prompt**, alongside `docs/handover.md`. The names here have to be exact: later stages and other teams' files depend on them. How you write the configuration is up to you; what things are called isn't.

## Names

| Thing | Name |
| --- | --- |
| Images | `carebook/carebook-<service>:<tag>`, for example `carebook/carebook-api:dev`. The local tag is `dev`. In Compose, write it as `${REGISTRY:-carebook}/carebook-<service>:${IMAGE_TAG:-dev}`, so later stages can build other tags and push to a registry |
| Services, and their DNS names, in Compose and Kubernetes | `gateway`, `web`, `api`, `worker`, `db`, `redis`, `mailpit` |
| Database, and database user | `carebook`, `carebook` |
| Compose volume for the database | `dbdata` |
| Kubernetes namespace | `carebook` |
| Kubernetes ConfigMap | `carebook-config`: every non-secret setting |
| Kubernetes Secret | `carebook-secrets`, with the keys `postgres-password` and `database-url` |
| Kubernetes labels | `app: <service>` on every Deployment, StatefulSet, pod template and Service selector |
| kind cluster | `carebook` |
| Helm chart, and release | `charts/carebook`, installed as the release `carebook` in the namespace `carebook` |

## Helm values

The chart's values must use these keys, because later stages set them: the EKS values file, the deploy pipeline, and the ECS set-up. Add more keys if you need them.

| Key | Default (kind) | Meaning |
| --- | --- | --- |
| `imageRepository` | `carebook` | Prefix of every image: `<imageRepository>/carebook-<service>:<imageTag>`. On AWS, the ECR registry |
| `imageTag` | `dev` | One tag for all four images. The pipeline sets it to the commit SHA |
| `imagePullPolicy` | `IfNotPresent` | |
| `existingSecret` | `carebook-secrets` | The Secret with `postgres-password` and `database-url`, created outside the chart |
| `api.replicas`, `worker.replicas`, `web.replicas`, `gateway.replicas` | `2`, `1`, `2`, `2` | |
| `api.autoscaling.enabled`, `.min`, `.max`, `.cpu` | `false`, `2`, `6`, `70` | The API's HorizontalPodAutoscaler, created only when enabled |
| `gateway.serviceType`, `gateway.nodePort` | `NodePort`, `30080` | `LoadBalancer` on EKS |
| `gateway.loadBalancerClass`, `gateway.serviceAnnotations` | `""`, `{}` | Set only when not empty. On EKS, the AWS load balancer's class and options |
| `postgres.enabled`, `postgres.storage` | `true`, `1Gi` | Run PostgreSQL in the cluster |
| `postgres.storageClassName` | `""` | Empty uses the cluster's default. On EKS, `carebook-gp3` |
| `email.mailpit`, `email.publicBaseUrl` | `true`, `http://localhost:8080` | Mailpit as the inbox; where links in emails point |

## AWS

| Thing | Name |
| --- | --- |
| Region | `us-east-1`, unless the team agrees another. Every stack has a `region` variable with this default |
| Terraform stacks | One folder each under `terraform/`: `state` (the state bucket), `aws-shared` (shared by both platforms), `aws-eks`, `aws-ecs` |
| Terraform state | The S3 bucket from the pre-work, with `use_lockfile = true` and `encrypt = true`. Key `carebook/<stack>.tfstate`. The bucket name goes in `terraform/backend.hcl`, which Git ignores; commit `backend.hcl.example` |
| Versions | Terraform `>= 1.10`; the AWS provider `~> 6.0`; community modules pinned to a major version: `terraform-aws-modules/vpc/aws ~> 6.0`, `terraform-aws-modules/eks/aws ~> 21.0` |
| Tags | `Project = "carebook"` and `ManagedBy = "terraform"` on everything, through the provider's `default_tags` |
| ECR repositories | `carebook-<service>`, with immutable tags and scan on push. The registry address is the output `registry` of `aws-shared` |
| Image tags on AWS | The short commit SHA: `git rev-parse --short HEAD`. Built for `linux/amd64` |
| EKS cluster | `carebook`, with Auto Mode, in its own VPC `10.40.0.0/16` with two public subnets and no NAT gateway |
| EKS one-time set-up | `deploy/eks/cluster-setup.yaml`: the `carebook` namespace and the StorageClass `carebook-gp3` (gp3, encrypted). Applied once by an admin |
| EKS values | `charts/carebook/values-eks.yaml`, holding only what differs from kind |
| GitHub deploy roles | `carebook-github-deploy` (pushes images and deploys, from `main` only) and `carebook-github-infra` (runs Terraform, from the `production` environment only) |

## Ports

| | Port |
| --- | --- |
| gateway, web, api, worker metrics | 8080, 3000, 8000, 9100 (from the handover) |
| The only port published on your laptop | **8080**, the gateway. Compose: `8080:8080`. kind: NodePort `30080`, mapped to `8080` |
| Mailpit's inbox, for developers | `8025`, bound to `127.0.0.1` only |
| PostgreSQL and Redis | **Never published.** Only reachable inside the app's network |

## Images

| Service | Base image |
| --- | --- |
| api, worker | `python:3.13-slim` |
| web | `node:24-slim` |
| gateway | `nginxinc/nginx-unprivileged:1.31-alpine` |
| PostgreSQL, Redis, Mailpit | `postgres:17-alpine`, `redis:8-alpine`, `axllent/mailpit:v1.34.0` |

Every image must:

- Use an exact base tag from this table. Never `latest`.
- Run as a non-root user: UID **10001** for api, worker and web; UID 101 (the image's own) for the gateway.
- Use a multi-stage build where there's a build step (web), or dependencies to install (api, worker), so build tools don't ship.
- Copy dependency files before the code, so code changes don't reinstall everything.
- Have a `.dockerignore` that keeps out `.env`, `.venv`, `node_modules`, `.next`, tests and Markdown.
- Apply the operating system's security updates at build time (`apt-get upgrade`, or `apk upgrade` on Alpine), because base images lag days or weeks behind published fixes.
- Have a `HEALTHCHECK` using the liveness endpoint from the handover.
- Contain no secrets, and no `.env` file.

## Settings and secrets

- Secrets come from the environment at run time, never from the image or from a file in Git.
- Compose reads `POSTGRES_PASSWORD` from `.env`, which Git ignores. `.env.example` is the template.
- In Kubernetes, `carebook-secrets` is created by hand with `kubectl create secret`. It's never written to a file in the repository.
- Terraform state, `terraform.tfvars` and `backend.hcl` never go in Git: state can hold secrets, and the others name your account's resources.

## Using AI assistants

- **Never paste** a `.env` file, a password, an access key, a token, Terraform state, a kubeconfig, or real patient data into an AI tool. Use placeholders such as `PASSWORD`.
- Give it context: this file, the handover, and the files it's changing.
- Treat what comes back as a first draft. Review it against the stage checklist, run the validators, and only then run it.
- Record what you asked and what it got wrong in `notes/ai-log.md`.
