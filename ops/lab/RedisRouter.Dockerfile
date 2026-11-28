FROM python:3.13-alpine
COPY ops/lab/redis-router.py /opt/redis-router.py
USER 65532:65532
ENTRYPOINT ["python","-u","/opt/redis-router.py"]
