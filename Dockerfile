FROM python:3.12-slim
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app app
RUN useradd --create-home tutor && mkdir /data && chown tutor /data
USER tutor
ENV DB_PATH=/data/tutor.db
EXPOSE 8002
CMD ["sh", "-c", "uvicorn app.asgi:app --host 0.0.0.0 --port ${PORT:-8002}"]
