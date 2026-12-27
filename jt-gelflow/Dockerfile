FROM python:3.12-slim

RUN apt-get update \
 && apt-get install -y --no-install-recommends git ca-certificates \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /opt
# Pinned clone of the upstream project (Apache-2.0). Pre-built dist/client is
# committed in the repo, so no Node build step is needed.
RUN git clone --depth 1 https://github.com/jasoncheng7115/jt-gelflow.git

WORKDIR /opt/jt-gelflow
RUN pip install --no-cache-dir -r requirements.txt \
 && ([ -f config.json ] || cp config.example.json config.json)

EXPOSE 8099 12201/udp 12202/tcp
CMD ["python3", "run.py"]
