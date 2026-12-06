# syntax=docker/dockerfile:1
FROM python:3.12-slim

# Avoid writing .pyc files, enable unbuffered logging, low-memory malloc, and set default HTTP port (7860 for HF Spaces)
ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1
ENV PYTHONMALLOC=malloc
ENV WEBHOOK_MAX_CONCURRENT_REQUESTS=32
ENV PORT=7860

# Create non-root user (UID 1000 required by Hugging Face Spaces)
RUN useradd -m -u 1000 user

WORKDIR /app

# Install Python dependencies cleanly without cache
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy application source code (sensitive/test files excluded via .dockerignore)
COPY --chown=user:user . .

# Ensure writable data directory for SQLite DB & WAL files under UID 1000
RUN mkdir -p /app/data && chown -R user:user /app

USER user
ENV HOME=/home/user \
    PATH=/home/user/.local/bin:$PATH

# Expose default container HTTP port (7860 for Hugging Face Spaces)
EXPOSE 7860

# Run PlayOrderBot (HTTP webhook mode when WEBHOOK_MODE=true, polling otherwise)
CMD ["python", "bot.py"]

