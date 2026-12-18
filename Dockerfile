FROM python:3.13-alpine

# The exporter uses only the standard library, so pip and its bundled wheels
# are not needed at runtime. Update the image's OS packages before scanning.
RUN apk upgrade --no-cache \
    && python -m pip uninstall -y pip \
    && rm -rf /usr/local/lib/python3.13/ensurepip

WORKDIR /app
COPY asus_exporter.py /app/asus_exporter.py
USER 65532:65532
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
ENTRYPOINT ["python3", "/app/asus_exporter.py"]
