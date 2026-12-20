FROM python:3.11-slim

# Устанавливаем Stockfish из репозитория Debian
RUN apt-get update && apt-get install -y --no-install-recommends \
    stockfish \
    && rm -rf /var/lib/apt/lists/*

# Проверяем, что бинарник на месте
RUN ls -la /usr/games/stockfish || which stockfish || true

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY main.py .
COPY static ./static

ENV STOCKFISH_PATH=/usr/games/stockfish
ENV STOCKFISH_DEPTH=20
ENV STOCKFISH_MOVETIME_MS=1500
ENV STOCKFISH_THREADS=1
ENV STOCKFISH_HASH_MB=128

EXPOSE 8000

CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]