FROM python:3.12-slim
WORKDIR /app
COPY pulse_docker/ /app/pulse_docker/
COPY pulse_web/ /app/pulse_web/
COPY --chown=65532:65532 config/ /app/config/
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
USER 65532:65532
EXPOSE 8080
CMD ["python3", "-m", "pulse_web", "--bind", "0.0.0.0", "--port", "8080"]
