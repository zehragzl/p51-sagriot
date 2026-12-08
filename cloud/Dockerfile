# Cloud service image: dependencies are baked in, so the containers also
# start without internet (greenhouse) and do not reinstall on every restart.
FROM python:3.12-slim
RUN pip install --no-cache-dir 'paho-mqtt>=2.0' numpy
WORKDIR /app
