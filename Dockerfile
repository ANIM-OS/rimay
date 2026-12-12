FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    QUECHUA_MODEL_CACHE=/opt/models \
    HF_HUB_DISABLE_TELEMETRY=1 \
    HF_HUB_DISABLE_IMPLICIT_TOKEN=1 \
    OMP_NUM_THREADS=4 \
    MKL_NUM_THREADS=4 \
    LD_LIBRARY_PATH=/usr/local/lib/python3.12/site-packages/nvidia/cublas/lib:/usr/local/lib/python3.12/site-packages/nvidia/cudnn/lib
WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg libgomp1 \
    && rm -rf /var/lib/apt/lists/*
COPY requirements-web.txt .
RUN pip install --index-url https://download.pytorch.org/whl/cu128 'torch>=2.6,<3' \
    && pip install -r requirements-web.txt
RUN pip install 'nvidia-cublas-cu12' 'nvidia-cudnn-cu12==9.*'

COPY models_core.py .
COPY web/fetch_models.py web/fetch_models.py
RUN mkdir -p /opt/models && python -m web.fetch_models
COPY web web
ENV HF_HUB_OFFLINE=1
RUN useradd --uid 10001 --no-create-home appuser
USER 10001
EXPOSE 8080
CMD ["sh", "-c", "exec uvicorn web.server:app --host 0.0.0.0 --port ${PORT:-8080} --no-access-log"]
