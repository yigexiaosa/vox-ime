FROM python:3.12-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY requirements.txt ./
RUN python -m pip install --no-cache-dir -r requirements.txt
COPY app/*.py ./app/
COPY scripts/docker_entrypoint.sh ./
RUN sed -i 's/\r$//' docker_entrypoint.sh
EXPOSE 8765 8767
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 CMD ["python", "-c", "import json, urllib.request; assert json.load(urllib.request.urlopen('http://127.0.0.1:8765/health',timeout=3))['status']=='ok'"]
ENTRYPOINT ["/bin/bash", "docker_entrypoint.sh"]
