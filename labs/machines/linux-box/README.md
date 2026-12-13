# linux-box

The Linux lab machine of Pragmo's **Linux & Bash** course (and, later, Networking Basics): Debian 12
on the same pinned base as `privesc-suid` and `asm-x86`. One image, several modes, chosen by the
lab spec's command (`lab-init <mode>`). The learner's terminal opens as `student` in
`/home/student`; checks run as root.

| Mode | Lab spec | What is there |
| --- | --- | --- |
| `explore` | `linux/explore` | No sudo. Processes to inspect and stop: `acme-scheduler` → `report-worker` (deploy), `slow-sync` (stops on TERM), `stuck-export` (ignores TERM), `log-writer` (holds a deleted 8 MB file in `/data`). `/data` is a 64 MB tmpfs with 18 MB of thumbnails. |
| `slow` | `linux/slow` | No sudo. `img-resize` (student) keeps the lab's CPU busy. |
| `admin` | `linux/admin` | `student` has sudo (password `student`); `cron` runs; the `shop` service is installed but stopped and disabled; the shop's pages are owned by root. |
| `client` | `linux/net` (`box`) | Nothing running, no sudo. |
| `server` | `linux/net` (`server`) | dropbear SSH on 22, `busybox httpd` on 8080 (`/srv/intranet`), a TCP status service on 9000; user `deploy` (password `deploy-2026`). |
| `broken` | `linux/broken-server` | `admin`, plus four faults: the shop's settings readable only by root, a debug log filling `/var/log/shop` (64 MB tmpfs) to 90 %, a `thumbnailer` using all the CPU, and `deploy ALL=(root) NOPASSWD: /usr/bin/find` in sudoers. |

Also inside:

- **`systemctl` and `journalctl`** (`bin/`): a stand-in for systemd, which can't run without
  privileges. It reads the same unit files (`/etc/systemd/system/*.service`), runs services as their
  `User=` in a session of their own, and keeps a journal in `/var/log/journal-lite`. `systemctl
  --version` says it is a stand-in.
- **`lab-scenario bad-deploy`** (root): puts a typo in the shop's settings and restarts it (lesson 7.2).
- **An offline apt repository** (`/srv/repo`, `repo/build-repo.sh`): `hello-acme`, `acme-tools`
  (depends on `hello-acme`) and `old-reporter` (installed). The Debian sources are removed.
- People: `student` (1000), `deploy` (1001, groups `www-data`, `backup-ops`), `alice`, `bob`.
- Man pages for every installed command; `ping` through unprivileged ICMP sockets; `dropbear` as the
  SSH server (OpenSSH's needs `SYS_CHROOT`) with OpenSSH's client and SFTP server (for `scp`).

Build (CI builds amd64 and arm64): `docker build -t cyberforge-lab-linux-box .`. A network that
blocks Debian's CDN can add `--build-arg DEBIAN_MIRROR=ftp.debian.org --build-arg
DEBIAN_SECURITY=security.debian.org`.
