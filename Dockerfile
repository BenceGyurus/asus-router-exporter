FROM python:3.13-slim

WORKDIR /app
COPY asus_exporter.py /app/asus_exporter.py
USER 65532:65532
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
ENTRYPOINT ["python3", "/app/asus_exporter.py"]
