FROM python:3.13-alpine3.21 AS builder

RUN apk add --no-cache \
        build-base \
        freetype-dev \
        jpeg-dev \
        zlib-dev

WORKDIR /build
COPY requirements.txt .
RUN python -m pip wheel --no-cache-dir --wheel-dir /wheels -r requirements.txt

FROM python:3.13-alpine3.21

RUN apk add --no-cache ca-certificates tzdata ttf-dejavu \
    && addgroup -S zeroinbox \
    && adduser -S -G zeroinbox -h /opt/zeroinbox zeroinbox

WORKDIR /opt/zeroinbox
COPY --from=builder /wheels /wheels
RUN python -m pip install --no-cache-dir --no-index --find-links=/wheels /wheels/*.whl \
    && rm -rf /wheels
COPY --chown=zeroinbox:zeroinbox . /opt/zeroinbox/

RUN mkdir -p /var/lib/zeroinbox/reports /var/lib/zeroinbox/logs \
    && chown -R zeroinbox:zeroinbox /var/lib/zeroinbox

ENV PYTHONPATH=/opt/zeroinbox \
    PYTHONUNBUFFERED=1 \
    ZEROINBOX_SERVICE_HOST=0.0.0.0 \
    ZEROINBOX_SERVICE_PORT=8080 \
    ZEROINBOX_REPORTS_DIR=/var/lib/zeroinbox/reports

USER zeroinbox
EXPOSE 8080
ENTRYPOINT ["python", "-m", "zeroinbox.service"]
