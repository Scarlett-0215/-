FROM python:3.12-slim
WORKDIR /app
COPY app.py engine.py reference.py report.py test_engine.py cloud_server.py dialogue.py ./
COPY reference_answers.json test_report.json acceptance_report.json ./
COPY web ./web
RUN useradd --create-home lab && mkdir records && chown lab:lab records
USER lab
ENV PORT=8080 PYTHONUNBUFFERED=1
EXPOSE 8080
CMD ["python", "cloud_server.py"]
