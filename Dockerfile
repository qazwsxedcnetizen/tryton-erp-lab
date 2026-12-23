FROM python:3.13-slim-bookworm
RUN apt-get update && apt-get install -y --no-install-recommends postgresql-client-15 && rm -rf /var/lib/apt/lists/*
WORKDIR /lab
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt psycopg2-binary==2.9.11
COPY accept.py pg_audit.py moves.sql ./
RUN useradd -u 10001 -m auditor
USER auditor
CMD ["python", "-u", "accept.py", "--postgres"]
