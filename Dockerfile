FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 BIND=0.0.0.0
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends openssl && rm -rf /var/lib/apt/lists/* && useradd -m fleet && chown fleet /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY fleet ./fleet
COPY static ./static
COPY tests ./tests
COPY main.py simulator.py run.sh LICENSE-RCS ./
USER fleet
EXPOSE 8443
CMD ["sh","run.sh"]
