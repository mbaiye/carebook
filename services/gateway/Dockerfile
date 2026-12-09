FROM nginxinc/nginx-unprivileged:1.31-alpine
# Base images lag behind security fixes, so apply them at build time.
USER root
RUN apk upgrade --no-cache
USER 101
COPY nginx.conf /etc/nginx/conf.d/default.conf
# nginx writes temporary files to /tmp. With a read-only file system that's a mounted volume,
# and on Fargate a volume takes its owner and permissions from the image's folder.
VOLUME ["/tmp"]
HEALTHCHECK --interval=15s --timeout=3s --retries=3 CMD ["wget", "-q", "-O", "/dev/null", "http://127.0.0.1:8080/gateway-health"]
