# Run with --network none; mount only the application database volume.
ARG PYTHON_BASE_IMAGE=python:3.12-slim
FROM ${PYTHON_BASE_IMAGE}
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY *.py ./
COPY features ./features
# Match the portal deployment's operator-configured database volume UID/GID at launch.
USER 10001:10001
ENTRYPOINT ["python","-m","features.workspace"]
CMD ["work","--forever","--kind","media"]
