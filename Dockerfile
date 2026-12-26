FROM python:3.12-slim

WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1

COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --no-cache-dir .

COPY web ./web
ENV WEB_DIR=/app/web DATA_DIR=/app/data

# Render and Railway set PORT; locally it defaults to 8000
CMD ["sh", "-c", "uvicorn research_agent.server:app --host 0.0.0.0 --port ${PORT:-8000} --proxy-headers"]
