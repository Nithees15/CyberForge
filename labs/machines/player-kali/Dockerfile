# player-kali: the learner's attacker box, with its tools already inside. Lab networks are
# internal (no internet), so nothing can be installed during a lab; everything the courses use
# is baked in here. Kali is a rolling release, so its base is followed by tag; the image this
# builds is what the catalog pins, by digest. Built only by CI (amd64 and arm64).
FROM kalilinux/kali-rolling
LABEL org.opencontainers.image.title="cyberforge-lab-player-kali" \
      org.opencontainers.image.description="The learner's attacker box for Pragmo and CyberForge labs, with its tools preinstalled." \
      org.opencontainers.image.source="https://github.com/Nithees15/CyberForge"
ENV DEBIAN_FRONTEND=noninteractive
RUN set -e; apt-get update \
 && apt-get install -y --no-install-recommends \
      nmap ncat netcat-openbsd curl wget dnsutils iputils-ping net-tools iproute2 \
      smbclient ldap-utils python3 python3-impacket sqlmap hydra john \
      vim-tiny less file jq ca-certificates libcap2-bin \
      # Wave 1 courses (docs/plan/outlines/wave1 in Pragmo): network, crypto, web and pentest tools.
      # tshark is not here: Network Security's capture box (net-pcaps) carries it, to keep Kali small.
      tcpdump dsniff arping openssh-client tnftp swaks openssl python3-scapy python3-cryptography \
      snmp mariadb-client ffuf nikto enum4linux-ng libimage-exiftool-perl \
 && rm -rf /var/lib/apt/lists/* \
 # Kali gives nmap file capabilities (raw sockets, admin). Labs run with every capability dropped
 # except NET_RAW, and the kernel refuses to start a program whose file capabilities exceed
 # that, so they are removed: nmap runs as a normal user (connect scans), as the courses expect.
 && setcap -r /usr/lib/nmap/nmap 2>/dev/null || true \
 && useradd --create-home --shell /bin/bash learner
WORKDIR /home/learner
CMD ["sleep", "infinity"]
