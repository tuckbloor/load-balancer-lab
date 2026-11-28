FROM nginx:stable-alpine

LABEL maintainer="tuckbloor"
LABEL description="Load Balancer Lab - Nginx Web Server"

COPY docker/nginx/default.conf /etc/nginx/conf.d/default.conf

WORKDIR /var/www/html

EXPOSE 80

CMD ["nginx", "-g", "daemon off;"]
