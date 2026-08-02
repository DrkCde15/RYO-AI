FROM python:3.11-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

EXPOSE 8000
EXPOSE 8321

CMD ["sh", "-c", "python -m api.server & python -m mcps.server --port 8321"]
