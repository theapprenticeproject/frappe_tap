FROM frappe/bench:latest

USER root

RUN apt-get -o Acquire::ForceIPv4=true update \
    && apt-get -o Acquire::ForceIPv4=true install -y --no-install-recommends postgresql-client ffmpeg \
    && rm -rf /var/lib/apt/lists/*

USER frappe
