FROM python:3.12-slim

# Add packages such as tesseract-ocr-hin here for other languages.
RUN apt-get update \
    && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-eng \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.lock .
RUN pip install --no-cache-dir -r requirements.lock
COPY docassist docassist
COPY samples samples

RUN useradd --create-home app && mkdir /data && chown app /data
USER app
ENV DATA_DIR=/data PYTHONUNBUFFERED=1
VOLUME /data
EXPOSE 8000
HEALTHCHECK --start-period=15s CMD ["python", "-c", "import urllib.request as u; u.urlopen('http://127.0.0.1:8000/healthz', timeout=4)"]

# One process on purpose: the work queue and login limits live in it.
CMD ["uvicorn", "docassist.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers"]
