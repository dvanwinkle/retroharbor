FROM --platform=$BUILDPLATFORM node:26-bookworm-slim AS web
WORKDIR /ui
COPY web/package*.json ./
RUN npm ci
COPY web/ .
RUN npm run build

# The server installs these on handhelds during provisioning (decision 028).
FROM --platform=$BUILDPLATFORM golang:1.26-bookworm AS agent
ARG VERSION=dev
WORKDIR /src
COPY agent/ .
RUN for arch in arm64 amd64; do \
      GOOS=linux GOARCH=$arch CGO_ENABLED=0 go build -trimpath -buildvcs=false -ldflags "-X main.version=$VERSION" -o /out/retroharbor-linux-$arch . ; \
    done && cp knulli/install.sh /out/

FROM python:3.15-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && mkdir /data /library && chown 10001:10001 /data
COPY server server
COPY --from=web /ui/dist web/dist
COPY --from=agent /out device
ENV DATA_DIR=/data LIBRARY_DIR=/library DEVICE_PORT=8443 DEVICE_FILES=/app/device PYTHONDONTWRITEBYTECODE=1
USER 10001:10001
EXPOSE 8000 8443
# An update copies the database before the server answers (decision 051). The first
# success ends the start period, so a long one does not delay a healthy start.
HEALTHCHECK --interval=15s --timeout=4s --start-period=10m CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health',timeout=3)"
CMD ["python","-m","uvicorn","server.main:app","--host","0.0.0.0","--no-access-log","--no-proxy-headers"]
