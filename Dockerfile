FROM python:3.11-slim-bookworm
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /app
COPY SmartVoyage/requirements.lock.txt /tmp/requirements.txt
RUN sed '/^pywin32==/d' /tmp/requirements.txt > /tmp/linux.txt \
    && pip install --no-cache-dir -r /tmp/linux.txt
COPY SmartVoyage /app/SmartVoyage
RUN groupadd --gid 10001 voyage && useradd --uid 10001 --gid voyage --create-home voyage \
    && mkdir -p /app/SmartVoyage/runtime && chown -R voyage:voyage /app/SmartVoyage
USER voyage
CMD ["python", "-m", "SmartVoyage.api.main"]
