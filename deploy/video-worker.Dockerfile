# Build from the source root. Match the portal database volume's UID/GID.
FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY *.py ./
COPY features ./features
USER 10001:10001
ENTRYPOINT ["python","-m","features.video_tools"]
CMD ["work","--forever"]
