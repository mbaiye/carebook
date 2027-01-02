
# Session 2: Kubernetes Deployment

## Objective
Migrate Carebook from Docker Compose to a local Kubernetes cluster.

## Activities Completed
- Installed kind and configured a local Kubernetes cluster.
- Built and loaded Docker images into the cluster.
- Created the carebook namespace.
- Configured Deployments, Services, ConfigMaps and Secrets.
- Configured PostgreSQL as a StatefulSet with persistent storage.
- Configured health checks, readiness probes and replicas.
- Exposed the application through the Gateway.
- Resolved deployment and database connectivity issues.
- Successfully completed end-to-end smoke testing.
- Deployed an updated Web image using a rolling update.
- Tested self-healing by deleting the database pod.
- Verified persistent storage.
- Simulated image pull failures and performed a successful rollback.

## Lessons Learned
- Kubernetes automates container orchestration.
- Services provide stable network access to matching pods.
- Persistent storage preserves data when pods are replaced.
- Rolling updates and rollbacks support application resilience.
