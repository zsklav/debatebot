# Stage 1: build the React interface into static files. Node is not in the final image.
FROM node:22-slim AS web
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY web/ ./
RUN npm run build

# Stage 2: the Python app, which serves the built files from web/dist.
FROM python:3.12-slim

RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    && rm -rf /var/lib/apt/lists/*

# Hugging Face Spaces runs containers as uid 1000. The app writes its local Qdrant
# store and embedding cache under /app/.data, so that user must own /app.
RUN useradd -m -u 1000 user && mkdir /app && chown user:user /app
USER user
ENV PATH=/home/user/.local/bin:$PATH \
    PYTHONUNBUFFERED=1
WORKDIR /app

COPY --chown=user:user requirements.txt .
COPY --chown=user:user requirements/ requirements/
RUN pip install --no-cache-dir --upgrade pip && pip install --no-cache-dir -r requirements.txt

COPY --chown=user:user . .
COPY --from=web --chown=user:user /web/dist web/dist

# The application never downloads models at runtime. Fetch the embedding model now;
# the build fails here if the download fails.
RUN python -m app.review.embedding download

# Don't bake secrets into the image. .env is excluded by .dockerignore; set keys
# as runtime secrets in your deploy platform (for example Hugging Face Spaces secrets).
# Without DATABASE_URL, accounts and reports are volatile and vanish on restart.
EXPOSE 8080

# One worker only: the local Qdrant store is not safe for several processes.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8080"]
