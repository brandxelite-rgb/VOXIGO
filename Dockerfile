ARG PYTHON_BASE_IMAGE=python:3.12-slim
FROM ${PYTHON_BASE_IMAGE}
WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
RUN groupadd --gid 10001 brandx && useradd --uid 10001 --gid brandx brandx && mkdir /data && chown brandx:brandx /data
COPY app.py core.py v2.py referrals.py tasks.py release.py sales_gate.py ./
COPY web/ web/
COPY features/ features/
USER brandx
ENV BRANDX_DB=/data/brandx.sqlite3 PYTHONUNBUFFERED=1
EXPOSE 8080
HEALTHCHECK CMD ["python","-c","import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/health',timeout=3)"]
ENTRYPOINT ["python","app.py"]
CMD ["serve","--host","0.0.0.0"]
