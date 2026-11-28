ARG APP_IMAGE

FROM ${APP_IMAGE} AS app

FROM nginx:stable-alpine

COPY --from=app /var/www/html/public /var/www/html/public

COPY ops/lab/nginx-release.conf.template \
    /etc/nginx/templates/default.conf.template

ENV NGINX_ENVSUBST_FILTER=^PHP_UPSTREAM$
