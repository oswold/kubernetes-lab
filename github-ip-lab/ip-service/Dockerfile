FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app.py .
# non-root user; /data is where the PersistentVolume is mounted
RUN useradd -u 1000 app && mkdir /data && chown 1000:1000 /data
USER 1000
EXPOSE 8000
# ONE worker: SQLite + background sync thread. Scale up with a real DB instead.
CMD ["gunicorn", "-b", "0.0.0.0:8000", "-w", "1", "--threads", "4", "app:app"]
