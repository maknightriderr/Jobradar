# CareerOS backend image: one image, three roles (api | worker | scan) chosen by SERVICE_ROLE.
FROM python:3.12-slim AS base
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt
COPY . .
RUN useradd --create-home --uid 10001 app && chown -R app /app && chmod +x scripts/*.sh
USER app
EXPOSE 8000
CMD ["./scripts/start.sh"]
