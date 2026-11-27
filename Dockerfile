FROM debian:trixie-slim

# Install base dependencies (no device access needed - pure transcription API)
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
    curl \
    procps \
    python3 \
    python3-pip \
    python3-venv

# Install model dependencies available from Debian (the rest come from pip)
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
    python3-numpy \
    python3-requests

# Install test dependencies (portaudio for sounddevice)
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
    portaudio19-dev \
    python3-evdev \
    python3-iniconfig \
    python3-mypy \
    python3-pluggy \
    python3-pygments \
    python3-pytest

# Set the UID/GID of the user:group to the IDs of the user using this Dockerfile
ARG USER=nonroot
ARG GROUP=nonroot
ARG UID=1000
ARG GID=1000
RUN echo user:group ${USER}:${GROUP}
RUN echo uid:gid ${UID}:${GID}
RUN getent group ${GROUP} || groupadd --non-unique --gid ${GID} ${GROUP}
RUN getent passwd ${USER} || useradd --uid ${UID} --gid ${GID} --create-home --shell /bin/bash ${USER}
RUN if [ "${GID}" != "1000" ] || [ "${UID}" != "1000" ]; then \
      groupmod --non-unique --gid ${GID} ${GROUP} && \
      usermod --uid ${UID} --gid ${GID} ${USER} && \
      chown -R ${UID}:${GID} /home/${USER}; \
    fi

# Hugging Face cache for the downloaded speech models (mounted from ~/.speech-to-text/models)
ENV HF_HOME=/models
RUN mkdir ${HF_HOME} && chown -R ${USER}:${USER} ${HF_HOME} && chmod 0700 ${HF_HOME}

WORKDIR /app
RUN chown -R ${USER}:${USER} /app && chmod 0700 /app
USER ${USER}

RUN whoami
RUN id

COPY --chown=nonroot:nonroot requirements.txt .
RUN cd /home/${USER} && python3 -m venv --system-site-packages venv && . venv/bin/activate
RUN . /home/${USER}/venv/bin/activate && python -m pip install -r requirements.txt
RUN echo "if [ -f /home/${USER}/venv/bin/activate  ]; then . /home/${USER}/venv/bin/activate; fi" >> /home/${USER}/.bashrc

COPY --chown=nonroot:nonroot transcription_server.py vocabulary_boost.py ./

# Expose the HTTP API port
EXPOSE 5000

HEALTHCHECK --interval=30s --timeout=10s --start-period=5s --retries=3 \
    CMD curl -f http://localhost:5000/health || exit 1

CMD ["/home/nonroot/venv/bin/python", "/app/transcription_server.py"]
