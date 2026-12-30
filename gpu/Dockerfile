FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 HF_HOME=/models
WORKDIR /gpu
COPY requirements.txt .
RUN pip install -r requirements.txt
COPY *.py ./
ENV HOST=0.0.0.0
EXPOSE 8100
CMD ["python", "server.py"]
