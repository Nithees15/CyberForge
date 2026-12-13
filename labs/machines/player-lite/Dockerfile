# player-lite: a small attacker box for the first Cybersecurity courses (Security Foundations,
# Computer Systems for Security), so a learner's first lab is a quick download. The same pinned
# Debian 12 base as linux-box, privesc-suid and asm-x86 (that layer is shared), with nmap, curl,
# ncat, dig and a few everyday tools. Courses that need more use player-kali.
FROM debian@sha256:e67eeead736ff7bbe258ef088bff683635c561b1fcfefad0806c1df4ab49ce0e
LABEL org.opencontainers.image.title="cyberforge-lab-player-lite" \
      org.opencontainers.image.description="A small attacker box (nmap, curl, ncat, dig) for Pragmo's first Cybersecurity labs." \
      org.opencontainers.image.source="https://github.com/Nithees15/CyberForge"
ENV DEBIAN_FRONTEND=noninteractive
# Where packages come from at build time (see linux-box).
ARG DEBIAN_MIRROR=deb.debian.org
ARG DEBIAN_SECURITY=deb.debian.org
RUN sed -i "s|http://deb.debian.org/debian-security|http://$DEBIAN_SECURITY/debian-security|; s|http://deb.debian.org/debian|http://$DEBIAN_MIRROR/debian|" /etc/apt/sources.list.d/debian.sources \
 && apt-get update \
 && apt-get install -y --no-install-recommends nmap ncat curl dnsutils iputils-ping netcat-openbsd less vim-tiny jq ca-certificates \
 && rm -rf /var/lib/apt/lists/* /var/cache/apt/*.bin /etc/apt/sources.list.d/debian.sources \
 # Labs drop every capability but NET_RAW: no file capabilities or SUID (they'd be refused), so nmap
 # runs connect scans as a normal user and ping uses unprivileged ICMP sockets.
 && cp /bin/ping /tmp/ping && mv /tmp/ping /bin/ping && chmod 755 /bin/ping \
 && useradd --uid 1000 --create-home --shell /bin/bash learner
WORKDIR /home/learner
USER learner
CMD ["sleep", "infinity"]
