# Multi-stage build: Node builds static files, then only those files are
# copied into a small Nginx image (no Node.js or source code in production).
FROM node:22-alpine AS build
WORKDIR /app
COPY package.json package-lock.json* ./
RUN if [ -f package-lock.json ]; then npm ci; else npm install; fi
COPY . .
# Vite inlines this at build time, so it is a build argument, not a runtime variable.
# "/api" = same origin, proxied by Nginx below. Use a full URL when the API is elsewhere.
ARG VITE_API_BASE_URL=/api
ENV VITE_API_BASE_URL=$VITE_API_BASE_URL
RUN npm test && npm run build

FROM nginx:1.27-alpine
# Where Nginx forwards /api, /admin and /static (host:port).
ENV BACKEND_UPSTREAM=backend:8000
# Makes the image's entrypoint export NGINX_LOCAL_RESOLVERS (DNS server from /etc/resolv.conf).
ENV NGINX_ENTRYPOINT_LOCAL_RESOLVERS=1
COPY nginx.conf /etc/nginx/templates/default.conf.template
COPY --from=build /app/dist /usr/share/nginx/html
EXPOSE 80
