FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1
WORKDIR /app

COPY pyproject.toml README.md ./
COPY src ./src
COPY sila2/state_estimation ./sila2/state_estimation

RUN pip install --no-cache-dir ".[sila2]"

ENTRYPOINT ["python", "-m", "vision_analyzer.state_estimation_sila2.main"]
