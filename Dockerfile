# Packs the assistant and LaneSure's data into one container for Google Cloud Run or any container host.
FROM python:3.12-slim
# Tesseract reads scans that are not in the extraction cache.
RUN apt-get update && apt-get install -y --no-install-recommends tesseract-ocr && rm -rf /var/lib/apt/lists/*
WORKDIR /srv
COPY app/requirements.txt app/requirements.txt
RUN pip install --no-cache-dir -r app/requirements.txt
# Download the small ONNX embedding model at build time so the container starts offline (failure is tolerated: BM25 still works).
RUN python -c "from fastembed import TextEmbedding; TextEmbedding('BAAI/bge-small-en-v1.5')" || true
COPY . .
# Build the knowledge base cache at build time, so the first request is fast.
RUN DENSE_ENABLED=false LLM_ENABLED=false python -c "import sys; sys.path.insert(0,'app'); from ingestion import kb; kb.build(force=True)" || true
# Keys and LLM_CHAIN are set as secrets or environment variables on the host, never in this file.
ENV LLM_CHAIN="https://api.groq.com/openai/v1|openai/gpt-oss-20b|GROQ_API_KEY,https://openrouter.ai/api/v1|google/gemma-4-31b-it:free|OPENROUTER_API_KEY"
CMD ["python", "app/app.py"]
