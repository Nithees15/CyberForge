# A Dockerfile is a recipe. Each line is one instruction, and Docker runs them
# top to bottom to produce an image. Nothing here executes when you build the
# image except RUN lines — CMD only describes what should happen later, when a
# container is started from the image.

# ---------------------------------------------------------------- 1. the base
# You never start from nothing. FROM picks an existing image to build on top of.
# `python:3.12-alpine` is an official image that already contains a minimal
# Linux userland (Alpine) and Python 3.12.
#
# Pin the tag. `python:3.12-alpine` is stable enough for a lab; `python:latest`
# would silently change under you between builds.
FROM python:3.12-alpine

# ------------------------------------------------------------ 2. where we work
# Every later instruction runs relative to this directory, and it is the
# starting directory inside the running container. It is created if missing.
WORKDIR /srv

# ------------------------------------------------------- 3. copy files in
# COPY takes files from *your machine* (the build context — the directory you
# point `docker build` at) and puts them into the image.
#
# The image is a snapshot: after this, the files live inside it. Changing
# app/index.html on your disk does NOT change an image you already built. You
# rebuild.
COPY app/ /srv/

# ------------------------------------------------------------ 4. a real user
# By default a container runs as root. Nothing here needs root, so we drop it.
#
# This is separate from CyberForge's `cap_drop: ALL`: capabilities are what root
# is *allowed* to do, USER is *who you are*. Belt and braces.
#
# `-S` creates a system user/group on Alpine. `-G` puts the user in the group.
RUN addgroup -S ctf && adduser -S -G ctf ctf && chown -R ctf:ctf /srv
USER ctf

# ------------------------------------------------------------- 5. documentation
# EXPOSE does not publish anything or open a firewall. It is a note in the image
# metadata saying "this listens on 8080". The actual publishing is decided when
# the container runs — in CyberForge, by the port mapping on the service.
#
# 8080 and not 80: binding a port below 1024 requires CAP_NET_BIND_SERVICE, and
# CyberForge drops all capabilities by default.
EXPOSE 8080

# ------------------------------------------------------------ 6. what to run
# CMD is the process the container starts with. When it exits, the container
# stops — a container is not a virtual machine, it is one process with its own
# filesystem and network view.
#
# The list form is preferred: it runs the binary directly, with no shell in
# between to mangle quoting or swallow signals.
CMD ["python", "-u", "server.py"]
