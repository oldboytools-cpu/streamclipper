FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    STREAMCLIPPER_WORK=/tmp/streamclipper

RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg \
    libgl1 \
    libglib2.0-0 \
    libgomp1 \
    ca-certificates \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY pyproject.toml README.md LICENSE ./
COPY src ./src
COPY cloud_worker ./cloud_worker
RUN python -m pip install --upgrade pip && python -m pip install ".[asr,vision-haar]"

CMD ["python", "cloud_worker/worker.py"]
