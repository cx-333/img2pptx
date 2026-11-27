FROM python:3.11-slim
RUN apt-get update && apt-get install -y --no-install-recommends libreoffice-impress poppler-utils fonts-noto-cjk fonts-liberation libglib2.0-0 libgl1 && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY . .
RUN pip install --no-cache-dir . && useradd --create-home app && mkdir -p /data && chown app:app /data /app
USER app
EXPOSE 7860
CMD ["python", "-m", "img2pptx.web", "--host", "0.0.0.0", "--root", "/data"]
