FROM python:3.13-slim
# Image reading (OpenCV) needs these two libraries.
RUN apt-get update && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt constraints.txt ./
RUN pip install --no-cache-dir -r requirements.txt -c constraints.txt
# English and Hindi reading models are built in. The folder stays writable because other
# OCR_LANGUAGES are downloaded on first use.
COPY ocr_models/*.onnx /usr/local/lib/python3.13/site-packages/rapidocr/models/
RUN useradd --uid 1000 --create-home sentia && mkdir /models \
 && chown -R sentia /models /usr/local/lib/python3.13/site-packages/rapidocr/models
USER sentia
ENV PYTHONUNBUFFERED=1 MODEL_CACHE_DIR=/models
# Search models are built in too: some free hosts forget downloads on every restart.
COPY app/__init__.py app/config.py app/
COPY app/services/__init__.py app/services/vectors.py app/services/
RUN python -c "from app.services import vectors as v; v.E5Embedder()(['x'], 'query'); v.Reranker()._score('x', ['x'])"
COPY alembic.ini start.sh ./
COPY alembic alembic
COPY app app
EXPOSE 8000
CMD ["sh", "start.sh"]
