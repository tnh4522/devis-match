FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# Install declared dependencies before copying app code so Docker caches this layer.
COPY pyproject.toml ./
RUN python -c "import tomllib; deps = tomllib.load(open('pyproject.toml', 'rb'))['project']['dependencies']; open('/tmp/reqs.txt', 'w').write('\n'.join(deps) + '\n')" \
    && pip install --upgrade pip \
    && pip install -r /tmp/reqs.txt \
    && rm -f /tmp/reqs.txt

COPY app ./app
COPY alembic.ini ./
COPY alembic ./alembic

RUN pip install --no-deps .

EXPOSE 8000

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
