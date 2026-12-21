FROM nginx:stable-alpine

ENV AUTH_UPSTREAM=auth-kavunbet-tools-service:3001
ENV DNS_RESOLVER=127.0.0.11
ENV NGINX_ENVSUBST_OUTPUT_DIR=/etc/nginx
ENV NGINX_ENVSUBST_FILTER="^(AUTH_UPSTREAM|DNS_RESOLVER)$"
COPY nginx.conf /etc/nginx/templates/nginx.conf.template
EXPOSE 3000
