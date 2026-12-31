FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# рабочие каталоги (в docker-compose пробрасываются volume'ами)
RUN mkdir -p /app/data /app/logs /app/knowledge /app/plugins /app/ai_tools /app/tools

EXPOSE 8000

# для доступа не с loopback нужен APP_TOKEN (см. run.py / docker-compose.yml)
CMD ["python", "run.py", "--host", "0.0.0.0", "--port", "8000"]
