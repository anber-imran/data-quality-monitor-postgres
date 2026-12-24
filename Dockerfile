FROM python:3.12-slim
WORKDIR /app
RUN pip install --no-cache-dir "psycopg[binary]>=3.2,<4"
COPY *.py schema.sql index.html ./
USER 10001
ENTRYPOINT ["python", "-B", "monitor.py"]
CMD ["serve"]
