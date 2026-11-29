FROM python:3.14-alpine@sha256:5862d971d1f0ae26b258cefa4e893556b1d3aba81bd2ff30888704ad378bab67
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PIP_NO_CACHE_DIR=1 \
    DJANGO_SETTINGS_MODULE=config.settings.production ISHCHI_ENV=production
WORKDIR /app
COPY requirements-production.lock ./
RUN apk upgrade --no-cache && apk add --no-cache openssl && test -x /usr/bin/openssl && python -m pip install --require-hashes --only-binary=:all: -r requirements-production.lock \
    && python -m pip uninstall -y pip && rm -rf /usr/local/lib/python3.14/ensurepip && addgroup -g 10001 ishchi && adduser -D -H -u 10001 -G ishchi ishchi \
    && mkdir -p /app/media /app/staticfiles && chown -R 10001:10001 /app
COPY --chown=10001:10001 manage.py ./
COPY --chown=10001:10001 apps ./apps
COPY --chown=10001:10001 config ./config
COPY --chown=10001:10001 static ./static
COPY --chown=10001:10001 templates ./templates
USER 10001:10001
# This setting uses a dummy DB and refuses production mode. No build-time secrets.
RUN ISHCHI_ENV=build DJANGO_SETTINGS_MODULE=config.settings.build python manage.py collectstatic --noinput
EXPOSE 8000
STOPSIGNAL SIGTERM
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD ["python", "-m", "config.container_health"]
CMD ["gunicorn", "--config", "config/gunicorn.py", "config.wsgi:application"]
