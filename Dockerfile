FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

# Domyślnie pusty (tylko localhost). Na zaufanej sieci: docker build --build-arg GUI_ALLOWED_HOSTS='*'
ARG GUI_ALLOWED_HOSTS=
ENV GUI_ALLOWED_HOSTS=${GUI_ALLOWED_HOSTS}

WORKDIR /app

COPY requirements.txt .
COPY ml/requirements-ml.txt ml/requirements-ml.txt
RUN pip install --no-cache-dir -r requirements.txt -r ml/requirements-ml.txt

COPY . .

RUN useradd --system --uid 10001 --create-home bot \
    && mkdir -p /app/data \
    && chown -R bot:bot /app

USER bot
CMD ["python", "dex_bot.py"]
