FROM python:3.13-slim
ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src
ENV HF_HOME=/models
RUN pip install ".[gcs]" \
 && python -c "from fashimi.recommender import weights; weights.fetch_all()" \
 && useradd --create-home app && mkdir /data && chown app /data
USER app
ENV FASHIMI_STORAGE_DIR=/data
EXPOSE 8000
CMD ["fashimi", "serve", "--host", "0.0.0.0"]
