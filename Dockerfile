FROM python:3.13-alpine
WORKDIR /app
COPY pyproject.toml ./
COPY src ./src
RUN pip install --no-cache-dir . && mkdir /data && chown 1000:1000 /data
USER 1000:1000
EXPOSE 8080
CMD ["python", "-m", "poranek"]
