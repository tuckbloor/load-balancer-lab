FROM redis:8-alpine
COPY --chmod=755 ops/lab/redis-start.sh /usr/local/bin/lab-redis-start
ENTRYPOINT ["/usr/local/bin/lab-redis-start"]
