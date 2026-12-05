# Образ агента: только стандартная библиотека + опциональный веб-стенд.
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    DB_PATH=/app/data/kassa.db

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY src ./src
COPY configs ./configs
COPY scripts ./scripts
COPY tests ./tests

RUN mkdir -p /app/data && useradd -m agent && chown -R agent /app
USER agent

ENTRYPOINT ["python", "-m", "src.main"]
CMD ["status"]
