FROM nginx:stable-alpine

ENV DNS_RESOLVER=127.0.0.11
ENV GATEWAY_SERVER_NAMES="localhost 127.0.0.1 gateway-kavunbet-tools"
ENV PUBLIC_SCHEME=http
ENV TRUSTED_PROXY=unix:

#Environment variable substitution
ENV NGINX_ENVSUBST_OUTPUT_DIR=/etc/nginx
ENV NGINX_ENVSUBST_FILTER="^(AUTH_UPSTREAM|DNS_RESOLVER|GATEWAY_SERVER_NAMES|PUBLIC_SCHEME|TRUSTED_PROXY)$"

COPY nginx.conf /etc/nginx/templates/nginx.conf.template

EXPOSE 3000
ENTRYPOINT [ "/docker-entrypoint.sh" ]
CMD ["nginx", "-g", "daemon off;"]
