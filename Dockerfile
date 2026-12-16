FROM --platform=$BUILDPLATFORM node:26-bookworm-slim AS web
WORKDIR /ui
COPY web/package*.json ./
RUN npm ci
COPY web/ .
RUN npm run build

FROM python:3.14-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && mkdir /data /library && chown 10001:10001 /data
COPY server server
COPY --from=web /ui/dist web/dist
ENV DATA_DIR=/data LIBRARY_DIR=/library DEVICE_PORT=8443 PYTHONDONTWRITEBYTECODE=1
USER 10001:10001
EXPOSE 8000 8443
HEALTHCHECK --interval=15s --timeout=4s --start-period=10s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health',timeout=3)"
CMD ["python","-m","uvicorn","server.main:app","--host","0.0.0.0","--no-access-log","--no-proxy-headers"]
