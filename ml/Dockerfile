# Image ML (V07/V10) : construite depuis la racine du depot.
#   docker build -f ml/Dockerfile -t dsig-ai-ml:local .
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONPATH=/app:/ml OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
WORKDIR /ml
RUN apt-get update && apt-get upgrade -y --no-install-recommends && apt-get install -y --no-install-recommends libgomp1 && rm -rf /var/lib/apt/lists/*
COPY app/requirements.txt /app/requirements.txt
COPY ml/requirements.txt /ml/requirements.txt
RUN pip install --no-cache-dir -r /ml/requirements.txt
COPY app/gateway /app/gateway
COPY ml/dsig_ml /ml/dsig_ml
USER 10001:10001
CMD ["python", "-m", "dsig_ml.handlers"]
