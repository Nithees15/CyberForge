# net-dns: a small DNS server (dnsmasq) for the networking labs. It answers for shop.lab, whose web
# server is the lab's machine called "web". The same pinned Debian 12 base as linux-box and
# player-lite, so a learner who has either downloads only a few MB.
FROM debian@sha256:e67eeead736ff7bbe258ef088bff683635c561b1fcfefad0806c1df4ab49ce0e
LABEL org.opencontainers.image.title="cyberforge-lab-net-dns" \
      org.opencontainers.image.description="A small DNS server for Pragmo's networking labs. Run only on an isolated network." \
      org.opencontainers.image.source="https://github.com/Nithees15/CyberForge"
ENV DEBIAN_FRONTEND=noninteractive
# Where packages come from at build time (see linux-box).
ARG DEBIAN_MIRROR=deb.debian.org
ARG DEBIAN_SECURITY=deb.debian.org
RUN sed -i "s|http://deb.debian.org/debian-security|http://$DEBIAN_SECURITY/debian-security|; s|http://deb.debian.org/debian|http://$DEBIAN_MIRROR/debian|" /etc/apt/sources.list.d/debian.sources \
 && apt-get update \
 && apt-get install -y --no-install-recommends dnsmasq-base iproute2 \
 && rm -rf /var/lib/apt/lists/* /var/cache/apt/*.bin /etc/apt/sources.list.d/debian.sources
COPY bin/ /usr/local/bin/
RUN sed -i 's/\r$//' /usr/local/bin/* && chmod 755 /usr/local/bin/*
HEALTHCHECK --interval=2s --timeout=3s --retries=30 CMD test -f /run/lab-ready
CMD ["dns-init"]
