FROM python:3.12-slim
WORKDIR /app
ENV PYTHONUNBUFFERED=1 PACKS_DIR=/app/data/packs STORE_DIR=/tmp/evidence-kb
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
COPY data ./data
EXPOSE 8000
CMD ["python", "-m", "app.server"]
