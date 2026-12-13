# linux-box: the Linux lab machine of Pragmo's Linux & Bash course (and Networking Basics). One
# image, five modes (lab-init): explore, slow, admin, server and broken. It shares its pinned
# Debian 12 base with privesc-suid and asm-x86, so that layer downloads once.
#
# Real systemd can't run under the lab rules (no privileged containers), so bin/systemctl and
# bin/journalctl are a small stand-in that reads the same unit files; "systemctl --version" says so.
# SSH is dropbear (OpenSSH's server needs SYS_CHROOT, which labs never get); the client is OpenSSH.
FROM debian@sha256:e67eeead736ff7bbe258ef088bff683635c561b1fcfefad0806c1df4ab49ce0e
LABEL org.opencontainers.image.title="cyberforge-lab-linux-box" \
      org.opencontainers.image.description="Linux lab machine for Pragmo's Linux & Bash course: users, permissions, processes, services, cron, apt and SSH. Run only on an isolated network." \
      org.opencontainers.image.source="https://github.com/Nithees15/CyberForge"
ENV DEBIAN_FRONTEND=noninteractive
# Where packages come from at build time (CI uses the default; a network that blocks the CDN can
# pass --build-arg DEBIAN_MIRROR=ftp.debian.org). The finished image has no package sources but
# its own course repository.
ARG DEBIAN_MIRROR=deb.debian.org
ARG DEBIAN_SECURITY=deb.debian.org
# Man pages are part of the course: keep them (Debian slim leaves them out).
RUN sed -i "s|http://deb.debian.org/debian-security|http://$DEBIAN_SECURITY/debian-security|; s|http://deb.debian.org/debian|http://$DEBIAN_MIRROR/debian|" /etc/apt/sources.list.d/debian.sources \
 && rm -f /etc/dpkg/dpkg.cfg.d/docker \
 && printf 'path-exclude /usr/share/doc/*\npath-include /usr/share/doc/*/copyright\npath-exclude /usr/share/locale/*\npath-include /usr/share/locale/locale.alias\n' > /etc/dpkg/dpkg.cfg.d/slim \
 && apt-get update \
 && apt-get install -y --no-install-recommends \
      sudo procps psmisc lsof man-db manpages less nano vim-tiny file cron \
      iproute2 iputils-ping curl ca-certificates netcat-openbsd openssh-client openssh-sftp-server dropbear-bin busybox xz-utils \
      dnsutils traceroute tcpdump \
 # The base's own commands (ls, grep, tar, passwd...) were installed without their man pages.
 && apt-get install -y --no-install-recommends --reinstall \
      coreutils findutils grep sed tar gzip bash util-linux passwd login mount hostname diffutils \
 && rm -rf /var/lib/apt/lists/* /var/cache/apt/*.bin \
 && mandb -q \
 # ping works through unprivileged ICMP sockets (Docker allows them): a plain copy drops its SUID
 # bit and file capabilities, which a lab's "no new privileges" would refuse.
 && cp /bin/ping /tmp/ping && mv /tmp/ping /bin/ping && chmod 755 /bin/ping \
 # dropbear runs the SFTP server (which scp uses) from here; Debian's package links it.
 && test -x /usr/lib/sftp-server
COPY repo/build-repo.sh /tmp/build-repo.sh
COPY rootfs/ /
COPY bin/ /usr/local/bin/
COPY opt/ /opt/
COPY seed/shop-access.log.txt /var/log/shop/access.log
COPY seed/auth.log.txt /var/log/auth.log
RUN set -e \
 # Files from a Windows checkout may have CRLF line endings: scripts and settings need LF.
 && find /usr/local/bin /opt /etc/shop /etc/systemd/system /etc/apt/sources.list.d /etc/sudo.conf /srv /home/student /var/log/shop /var/log/auth.log /tmp/build-repo.sh -type f -exec sed -i 's/\r$//' {} + \
 # Files from a Windows checkout arrive executable: settings, pages and logs are 644, programs 755.
 && find /etc/shop /etc/systemd/system /etc/apt/sources.list.d /etc/sudo.conf /srv /home/student /var/log/shop /var/log/auth.log -type f -exec chmod 644 {} + \
 && chmod 755 /usr/local/bin/* /opt/acme/bin/* /opt/shop/bin/* /tmp/build-repo.sh \
 && bash /tmp/build-repo.sh && rm /tmp/build-repo.sh \
 && rm -f /etc/apt/sources.list.d/debian.sources /etc/apt/sources.list \
 && dpkg -i /srv/repo/old-reporter_0.9_all.deb \
 # People: the learner, a deploy account, two staff members.
 && useradd --uid 1000 --create-home --shell /bin/bash student \
 && useradd --uid 1001 --create-home --shell /bin/bash --groups www-data deploy \
 && useradd --uid 1002 --create-home --shell /bin/bash alice \
 && useradd --uid 1003 --create-home --shell /bin/bash bob \
 && groupadd --gid 2000 backup-ops && usermod -aG backup-ops deploy \
 && echo 'student:student' | chpasswd && echo 'deploy:deploy-2026' | chpasswd \
 && usermod -p '*' alice && usermod -p '*' bob \
 && chmod 755 /home/* \
 # The learner's practice files (lesson 4.2) and a release folder with a dangling link (2.2).
 && cp -r /home/student/perm-practice /tmp/pp && rm -rf /home/student/perm-practice && mv /tmp/pp /home/student/perm-practice \
 && ssh-keygen -q -t ed25519 -N '' -C practice-key -f /home/student/perm-practice/id_ed25519 \
 && chmod 644 /home/student/perm-practice/id_ed25519 /home/student/perm-practice/deploy.sh /home/student/perm-practice/notes.txt \
 && chmod 700 /home/student/perm-practice/public \
 && mkdir -p /opt/acme/releases/v1 /opt/acme/releases/v2 \
 && echo 'version 1' > /opt/acme/releases/v1/VERSION && echo 'version 2' > /opt/acme/releases/v2/VERSION \
 && ln -s /opt/acme/releases/v3 /opt/acme/current \
 && chown -R student:student /home/student \
 # The shop: its pages owned by root (lesson 4.3 hands them to www-data), its logs.
 && chown -R root:root /srv/shop && chmod 644 /etc/shop/shop.conf \
 && chown -R www-data:www-data /var/log/shop && chmod 640 /var/log/auth.log && chown root:adm /var/log/auth.log \
 && mkdir -p /etc/systemd/system/multi-user.target.wants /run/units /var/log/journal-lite /etc/dropbear /data \
 && printf '\n# Pragmo lab\necho "box: Debian 12 in Pragmo'"'"'s Linux lab. No internet; Reset lab brings back a fresh machine."\n' >> /home/student/.bashrc
HEALTHCHECK --interval=2s --timeout=3s --retries=30 CMD test -f /run/lab-ready
WORKDIR /
CMD ["lab-init", "explore"]
