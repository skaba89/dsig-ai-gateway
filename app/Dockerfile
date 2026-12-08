FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY gateway ./gateway
COPY alembic.ini ./alembic.ini
COPY migrations ./migrations
# Unprivileged by default; compose overrides the UID/GID to match the owner
# of the 0600 secrets file so that root is never needed.
USER 10001:10001
EXPOSE 8000
CMD ["uvicorn","gateway.main:create_app","--factory","--host","0.0.0.0","--port","8000","--no-access-log","--limit-concurrency","8"]
