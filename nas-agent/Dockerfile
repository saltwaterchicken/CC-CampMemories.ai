# CampMemories.ai server app. Plain Docker: runs the same on Synology DSM (Container Manager),
# UGREEN UGOS (Docker app), Unraid, or any Linux machine, on Intel/AMD (amd64) and ARM (arm64).
FROM python:3.12-alpine

# ffprobe reads file details (it comes with the ffmpeg package; the app never transcodes).
# tzdata lets TZ set the local time used for the daily wake-up.
RUN apk add --no-cache ffmpeg tzdata

WORKDIR /app
COPY pyproject.toml ./
COPY src ./src
RUN pip install --no-cache-dir . && rm -rf /root/.cache

ENV CAMPMEMORIES_FOOTAGE=/footage/* \
    CAMPMEMORIES_DATA=/data \
    CAMPMEMORIES_PORT=8750 \
    PYTHONUNBUFFERED=1

VOLUME ["/data"]
EXPOSE 8750
HEALTHCHECK --interval=60s --timeout=5s --start-period=20s \
    CMD python -c "import os,urllib.request; urllib.request.urlopen('http://127.0.0.1:%s/health' % os.environ.get('CAMPMEMORIES_PORT','8750'), timeout=4)"

CMD ["campmemories-server"]
