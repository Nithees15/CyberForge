# asm-x86: the toolchain for Pragmo's x86-64 Assembly course (nasm, ld, gdb, make). Programs are
# built and run on Linux in Docker, so system calls and output are the same on Windows and Macs
# (no ELF versus Mach-O differences). On Apple Silicon this is the amd64 image, run under
# emulation, because the course is about x86-64. Built only by CI.
FROM debian@sha256:e67eeead736ff7bbe258ef088bff683635c561b1fcfefad0806c1df4ab49ce0e
LABEL org.opencontainers.image.title="cyberforge-lab-asm-x86" \
      org.opencontainers.image.description="x86-64 assembly toolchain (nasm, binutils, gdb) for Pragmo's Assembly course." \
      org.opencontainers.image.source="https://github.com/Nithees15/CyberForge"
ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update \
 && apt-get install -y --no-install-recommends nasm binutils gdb make file \
 && rm -rf /var/lib/apt/lists/* \
 && useradd --create-home --shell /bin/bash learner
WORKDIR /home/learner
USER learner
CMD ["sleep", "infinity"]
