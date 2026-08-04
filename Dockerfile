FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    GST_API_HOST=0.0.0.0 \
    GST_API_PORT=8000

WORKDIR /app

RUN addgroup --system gstapp && adduser --system --ingroup gstapp gstapp

COPY requirements-api.txt ./requirements-api.txt
RUN pip install --no-cache-dir --upgrade -r requirements-api.txt

COPY --chown=gstapp:gstapp api ./api
COPY --chown=gstapp:gstapp config ./config
COPY --chown=gstapp:gstapp models ./models
COPY --chown=gstapp:gstapp pdf ./pdf
COPY --chown=gstapp:gstapp reports ./reports
COPY --chown=gstapp:gstapp services ./services
COPY --chown=gstapp:gstapp web_api.py ./web_api.py

RUN mkdir -p /app/output/pdf /app/output/reports && chown -R gstapp:gstapp /app/output

USER gstapp

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=10s --start-period=30s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=5)" || exit 1

CMD ["uvicorn", "api.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips", "*", "--no-server-header", "--no-date-header"]
