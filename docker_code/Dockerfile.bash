# Image for checking bash/Linux examples (destileria.py). Build once:
#   docker build -t destileria-bash -f docker_code/Dockerfile.bash docker_code
# Runs with no network; every example gets a fresh container with the sample files from fixture.sh.
FROM ubuntu:24.04
ENV DEBIAN_FRONTEND=noninteractive LANG=C.UTF-8 TZ=UTC
RUN apt-get update && apt-get install -y --no-install-recommends \
      coreutils findutils grep sed gawk diffutils file tree less procps psmisc iproute2 iputils-ping \
      tar gzip bzip2 xz-utils zip unzip jq bc util-linux passwd sudo acl attr rsync git curl wget \
      openssh-client net-tools dnsutils lsof strace time cron at \
    && rm -rf /var/lib/apt/lists/*
COPY fixture.sh /opt/fixture.sh
RUN chmod +x /opt/fixture.sh && mkdir -p /work
WORKDIR /work
