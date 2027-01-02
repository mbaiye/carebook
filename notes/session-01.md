
# Session 1: Docker and Docker Compose

## Objective
Containerize and deploy the Carebook healthcare application locally.

## Activities Completed
- Configured Docker Desktop.
- Worked with Docker images, containers, volumes and environment variables.
- Built and ran the Carebook application using Docker Compose.
- Configured four main application services: API, Web, Worker and Gateway.
- Integrated three supporting dependencies: PostgreSQL, Redis and Mailpit.
- Configured health checks and service communication.
- Validated the application through smoke testing.

## Dockerfile Hardening
- Started hardening the API Dockerfile to reduce image size and improve security.
- Configured non-root execution.
- Reviewed dependency management and Docker layer caching.
- Worked on cross-platform compatibility in compose.yaml.

## Lessons Learned
- Difference between images and containers.
- Docker Compose service configuration.
- Container networking and persistent storage.
- Importance of secure and optimized Docker images.
