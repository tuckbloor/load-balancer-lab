FROM php:8.5-fpm-bookworm

LABEL maintainer="tuckbloor"
LABEL description="Load Balancer Lab - Laravel 13 PHP 8.5 FPM"

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        unzip \
        libicu-dev \
        libzip-dev \
    && docker-php-ext-install -j$(nproc) \
        pdo_mysql \
        bcmath \
        intl \
        zip \
        pcntl \
        sockets \
    && pecl install redis \
    && docker-php-ext-enable redis \
    && apt-get clean \
    && rm -rf /var/lib/apt/lists/* /tmp/pear

COPY --from=composer:2 /usr/bin/composer /usr/local/bin/composer

COPY docker/php/php.ini /usr/local/etc/php/conf.d/99-app.ini

WORKDIR /var/www/html

USER www-data

EXPOSE 9000

CMD ["php-fpm", "-F"]
