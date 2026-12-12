# web-basic: "Acme Staff Portal", a login with a SQL injection (see app.py).
# Standard library only; the base is pinned by digest (multi-arch: amd64 and arm64).
FROM python@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016
LABEL org.opencontainers.image.title="cyberforge-lab-web-basic" \
      org.opencontainers.image.description="Training target: a login vulnerable to SQL injection. Run only on an isolated network." \
      org.opencontainers.image.source="https://github.com/Nithees15/CyberForge"
RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin portal
WORKDIR /srv/portal
COPY app.py .
USER portal
ENV PORT=8000 PYTHONUNBUFFERED=1
EXPOSE 8000
HEALTHCHECK --interval=5s --timeout=3s --retries=10 CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=2)"]
CMD ["python", "app.py"]
