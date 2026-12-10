FROM python:3.14-alpine
RUN adduser -D app && mkdir /data && chown app /data
USER app
WORKDIR /app
COPY app.py index.html ./
COPY fonts fonts
ENV HOST=0.0.0.0 DB=/data/app.db
EXPOSE 8000
CMD ["python", "app.py"]
