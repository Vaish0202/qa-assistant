FROM public.ecr.aws/docker/library/python:3.13-slim

COPY --from=public.ecr.aws/awsguru/aws-lambda-adapter:1.0.1 /lambda-adapter /opt/extensions/lambda-adapter

ENV PORT=8080 \
    AWS_LWA_READINESS_CHECK_PATH=/api/health \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /var/task

COPY requirements-lambda.txt .
RUN pip install --no-cache-dir -r requirements-lambda.txt

# App code only
COPY main.py ./
COPY agents ./agents
COPY api ./api
COPY auth ./auth
COPY database ./database
COPY integrations ./integrations
COPY ml_classifier ./ml_classifier
COPY models ./models

CMD ["sh", "-c", "exec python -m uvicorn main:app --host 0.0.0.0 --port ${PORT}"]