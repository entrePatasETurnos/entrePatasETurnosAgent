# Local lab only: never published or deployed.
FROM python:3.12-slim-bookworm
WORKDIR /app
COPY server.py ./
COPY static/ ./static/
USER 10001:10001
CMD ["python", "-u", "server.py"]
