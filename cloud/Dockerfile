# Cloud service image: dependencies and the Chronos weights are baked in, so
# the containers also start without internet (greenhouse) and do not
# reinstall on every restart.
#   docker compose build                       # with Chronos (~1.5 GB, Pi 5 or server)
#   docker compose build --build-arg CHRONOS=0 # without Chronos (small)
FROM python:3.12-slim
ARG CHRONOS=1
ARG CHRONOS_MODEL=amazon/chronos-bolt-tiny
ENV HF_HOME=/opt/hf
RUN pip install --no-cache-dir 'paho-mqtt>=2.0' numpy
RUN if [ "$CHRONOS" = "1" ]; then \
      pip install --no-cache-dir torch --index-url https://download.pytorch.org/whl/cpu && \
      pip install --no-cache-dir chronos-forecasting && \
      python -c "import torch; from chronos import BaseChronosPipeline as P; P.from_pretrained('$CHRONOS_MODEL', device_map='cpu', torch_dtype=torch.float32); print('chronos ok')"; \
    fi
# weights are in the image now: never try the network at run time
ENV HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1
WORKDIR /app
