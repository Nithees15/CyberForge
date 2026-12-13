# ad-samba: a small Active Directory domain controller (Samba 4) for the AD basics labs:
# domain LAB.PRAGMO.TEST, with users, groups and a share to enumerate.
# Built only by CI (it installs Samba from Debian's packages); amd64 and arm64.
FROM debian@sha256:e67eeead736ff7bbe258ef088bff683635c561b1fcfefad0806c1df4ab49ce0e
LABEL org.opencontainers.image.title="cyberforge-lab-ad-samba" \
      org.opencontainers.image.description="Training target: a Samba Active Directory domain controller. Run only on an isolated network." \
      org.opencontainers.image.source="https://github.com/Nithees15/CyberForge"
ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update \
 && apt-get install -y --no-install-recommends samba samba-ad-dc samba-ad-provision winbind krb5-user ldb-tools smbclient ca-certificates \
 && rm -rf /var/lib/apt/lists/* /etc/samba/smb.conf
COPY entrypoint.sh /usr/local/bin/entrypoint.sh
RUN chmod 755 /usr/local/bin/entrypoint.sh
EXPOSE 53 88 135 139 389 445 464 636
HEALTHCHECK --interval=5s --timeout=5s --retries=30 --start-period=20s CMD ["smbclient", "-N", "-L", "127.0.0.1"]
ENTRYPOINT ["/usr/local/bin/entrypoint.sh"]
