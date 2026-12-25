FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 HOST=0.0.0.0 PORT=8000 TOMATO_DB=/data/tomato.db
WORKDIR /service
COPY requirements.txt .
RUN python -m pip install --no-cache-dir -r requirements.txt \
    && python -c "import sqlite3; sqlite3.connect(':memory:').execute('CREATE VIRTUAL TABLE smoke USING rtree(id,x1,x2,y1,y2)')" \
    && useradd --system --uid 10001 tomato && mkdir /data && chown tomato /data
COPY tomato ./tomato
USER tomato
EXPOSE 8000
VOLUME ["/data"]
HEALTHCHECK --interval=30s --timeout=5s --retries=3 CMD python -c "import urllib.request,os; urllib.request.urlopen('http://127.0.0.1:'+os.environ['PORT']+'/health',timeout=4)"
CMD ["python","-m","tomato"]
