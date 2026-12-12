# privesc-suid: a Linux box where the learner signs in as "student" and must become root.
# The mistake: /usr/bin/find carries the SUID bit, so it runs as root for anyone
# (find . -exec /bin/sh -p \; gives a root shell). The flag is placed at /root/flag.txt when the
# lab starts (made for each learner); /root is closed to other users.
# No packages are installed: everything needed is in the pinned base (amd64 and arm64).
FROM debian@sha256:e67eeead736ff7bbe258ef088bff683635c561b1fcfefad0806c1df4ab49ce0e
LABEL org.opencontainers.image.title="cyberforge-lab-privesc-suid" \
      org.opencontainers.image.description="Training target: privilege escalation through a SUID binary. Run only on an isolated network." \
      org.opencontainers.image.source="https://github.com/Nithees15/CyberForge"
RUN useradd --uid 1000 --create-home --shell /bin/bash student \
 && chmod 700 /root \
 && chmod u+s /usr/bin/find \
 && printf 'Welcome, student.\nSomething on this box runs with more rights than it should.\nYour goal: read /root/flag.txt.\n' > /etc/motd \
 && echo 'cat /etc/motd' >> /home/student/.bashrc
WORKDIR /home/student
CMD ["sleep", "infinity"]
