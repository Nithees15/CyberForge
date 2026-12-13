#!/bin/bash
# Builds the lab's offline apt repository (/srv/repo): three tiny packages made for the course,
# indexed by hand (Packages and Release), so "apt update" and "apt install" work with no internet.
set -eu
out=/srv/repo
mkdir -p "$out"
pkg() { # name version depends description file-path file-content
  local d; d=$(mktemp -d)
  mkdir -p "$d/DEBIAN" "$d$(dirname "$5")"
  printf '%s\n' "$6" > "$d$5"; chmod 755 "$d$5"
  {
    echo "Package: $1"; echo "Version: $2"; echo "Architecture: all"
    echo "Maintainer: Acme IT <it@acme.example>"; [ -n "$3" ] && echo "Depends: $3"
    echo "Section: utils"; echo "Priority: optional"; echo "Description: $4"
  } > "$d/DEBIAN/control"
  dpkg-deb --root-owner-group --build "$d" "$out/${1}_${2}_all.deb" >/dev/null
  rm -rf "$d"
}
pkg hello-acme 1.0 "" "Prints Acme's greeting" /usr/bin/hello-acme '#!/bin/sh
echo "Hello from Acme IT. Have a good shift."'
pkg acme-tools 1.2 "hello-acme" "Small tools for Acme's servers" /usr/bin/acme-disk-report '#!/bin/sh
echo "Disk use on $(hostname):"; df -h / | tail -n 1'
pkg old-reporter 0.9 "" "The old report tool (replaced by acme-tools)" /usr/bin/old-reporter '#!/bin/sh
echo "old-reporter: this tool is retired"'
cd "$out"
: > Packages
for deb in *.deb; do
  dpkg-deb -f "$deb" >> Packages
  echo "Filename: ./$deb" >> Packages
  echo "Size: $(stat -c %s "$deb")" >> Packages
  echo "MD5sum: $(md5sum "$deb" | cut -d' ' -f1)" >> Packages
  echo "SHA256: $(sha256sum "$deb" | cut -d' ' -f1)" >> Packages
  echo >> Packages
done
gzip -9kn Packages
{
  echo "Origin: Acme IT"; echo "Label: Acme course repository"; echo "Suite: stable"; echo "Codename: acme"
  echo "Date: Mon, 01 Jun 2026 00:00:00 UTC"; echo "Architectures: all"; echo "Components: ./"
  echo "SHA256:"
  for f in Packages Packages.gz; do echo " $(sha256sum "$f" | cut -d' ' -f1) $(stat -c %s "$f") $f"; done
} > Release
