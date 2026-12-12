#!/bin/sh
# Provisions the training domain on first start (each lab starts from a clean container), then
# runs Samba in the foreground. The passwords are training values, on an isolated network only.
# Extended attributes (Samba's NT ACLs) are kept in Samba's own database files (posix:eadb,
# xattr_tdb), because writing "security." attributes to the filesystem needs CAP_SYS_ADMIN,
# which labs never get.
set -e
if [ ! -f /var/lib/samba/private/sam.ldb ]; then
  samba-tool domain provision --realm=LAB.PRAGMO.TEST --domain=LAB --server-role=dc \
    --dns-backend=SAMBA_INTERNAL --adminpass='Adm1n!Lab2026' \
    --option="dns forwarder = 127.0.0.1" \
    --option="posix:eadb = /var/lib/samba/private/eadb.tdb" \
    --option="xattr_tdb:file = /var/lib/samba/private/xattr.tdb" \
    --option="vfs objects = dfs_samba4 acl_xattr xattr_tdb" >/dev/null
  cp /var/lib/samba/private/krb5.conf /etc/krb5.conf
  samba-tool user create jdoe 'Summer2024!' --given-name=John --surname=Doe >/dev/null
  samba-tool user create svc_backup 'Backup#2019' --description='Backup service account' >/dev/null
  samba-tool group add 'IT Support' >/dev/null
  samba-tool group addmembers 'IT Support' jdoe >/dev/null
  mkdir -p /srv/shares/public && printf 'Reminder: the backup account password is in the IT wiki.\n' > /srv/shares/public/README.txt
  printf '\n[public]\n  path = /srv/shares/public\n  read only = yes\n  guest ok = yes\n' >> /etc/samba/smb.conf
fi
# The flag file is copied in just after the container starts: wait for it, then share it.
if [ -n "$LAB_FLAG_FILE" ]; then
  ( for i in $(seq 1 120); do
      if [ -f "$LAB_FLAG_FILE" ]; then cp "$LAB_FLAG_FILE" /srv/shares/public/.flag; break; fi
      sleep 1
    done ) &
fi
exec samba --foreground --no-process-group
