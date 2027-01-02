
# AI Usage and Validation Log

## Task 1: Kubernetes Manifest Creation

### What I asked the AI
Translate the existing Docker Compose configuration into Kubernetes manifests for a kind cluster.

### What went wrong
The Secret key names did not match the keys referenced in the Kubernetes manifests.

### How I identified it
I examined pod events using kubectl describe pod and identified CreateContainerConfigError.

### How I resolved it
I corrected the Secret key names to match the manifests.

## Task 2: PostgreSQL Deployment

### What went wrong
PostgreSQL entered CrashLoopBackOff due to filesystem permission issues.

### How I identified it
I examined the container logs and found permission errors involving chmod and chown.

### How I resolved it
I corrected the PostgreSQL security and storage permission configuration.

## Task 3: API Dockerfile Hardening

### What I asked the AI
Optimize the API Dockerfile, reduce unnecessary dependencies and configure non-root execution without breaking application functionality.

### Validation
The AI reported a successful build, UID/GID 10001:10001 and successful health endpoint responses.

### Lessons Learned
AI-generated configurations must be reviewed and tested before deployment.
