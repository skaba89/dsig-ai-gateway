FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /app
# Patch base-image build tooling and its vendored packages (CVE-2025-47273,
# CVE-2026-23949, CVE-2026-24049).
RUN python -m pip install --no-cache-dir \
    "pip==26.3.1" "setuptools==84.2.0" "jaraco.context==6.1.0" "wheel==0.46.2"
# Tesseract (Apache-2.0) + langues fra/eng pour l'OCR V05. Version figee par la
# distribution de l'image de base ; consignee dans le rapport de qualification.
# apt-get upgrade : correctifs de securite Debian (exige par le scan Trivy en CI).
RUN apt-get update && apt-get upgrade -y --no-install-recommends && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-fra tesseract-ocr-eng  && rm -rf /var/lib/apt/lists/*
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
    && pip check \
    && rm -rf /usr/local/lib/python3.12/site-packages/pip \
              /usr/local/lib/python3.12/site-packages/pip-*.dist-info \
              /usr/local/bin/pip /usr/local/bin/pip3 /usr/local/bin/pip3.12
COPY gateway ./gateway
COPY alembic.ini ./alembic.ini
COPY migrations ./migrations
# Unprivileged by default; compose overrides the UID/GID to match the owner
# of the 0600 secrets file so that root is never needed.
USER 10001:10001
EXPOSE 8000
CMD ["uvicorn","gateway.main:create_app","--factory","--host","0.0.0.0","--port","8000","--no-access-log","--no-server-header","--limit-concurrency","8"]
