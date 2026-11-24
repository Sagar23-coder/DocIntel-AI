FROM node:22-bookworm-slim AS web
WORKDIR /src
COPY frontend/package*.json ./
RUN test -f package-lock.json && npm ci --ignore-scripts --no-audit --no-fund && npm audit --audit-level=high
COPY frontend/ .
RUN npm run build

FROM python:3.11-slim-bookworm
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 DOCINTEL_DATA=/data DOCINTEL_DEPLOYMENT=public DOCINTEL_FRONTEND=/app/frontend/dist
WORKDIR /app
COPY backend/requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt && useradd -m -u 10001 docintel && mkdir -p /data /app/frontend && chown -R docintel:docintel /data /app
COPY --chown=docintel:docintel backend/ /app/backend/
COPY --chown=docintel:docintel evaluation/ /app/evaluation/
COPY --from=web --chown=docintel:docintel /src/dist /app/frontend/dist
USER docintel
WORKDIR /app/backend
EXPOSE 8000
CMD ["python","-m","uvicorn","app.main:app","--host","0.0.0.0","--port","8000","--workers","1","--no-access-log","--no-server-header","--no-proxy-headers","--limit-concurrency","64"]
