FROM python:3.13-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 TRACEFIELD_BIND=0.0.0.0 TRACEFIELD_DATA=/var/lib/tracefield
WORKDIR /srv/tracefield
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt && useradd --system --uid 10001 tracefield && install -d -o tracefield /var/lib/tracefield
COPY *.py ./
COPY static ./static
COPY templates ./templates
USER tracefield
EXPOSE 8174
CMD ["python","app.py"]
