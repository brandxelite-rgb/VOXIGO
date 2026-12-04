ARG PYTHON_BASE_IMAGE=python:3.12-slim
FROM ${PYTHON_BASE_IMAGE}
WORKDIR /app
RUN python -m pip install --no-cache-dir Pillow==13.0.0
COPY *.py ./
COPY features ./features
USER 10001:10001
ENTRYPOINT ["python","-m","features.photo_tools"]
CMD ["--db","/data/brandx.sqlite3"]
