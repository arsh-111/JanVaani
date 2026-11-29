FROM node:22-alpine AS build
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY . .
RUN npm run build

FROM nginx:1.27-alpine
# nginx.conf is a template: docker/configure-nginx.sh fills in PORT / BACKEND_URL / DNS at start (defaults = compose)
COPY nginx.conf /etc/nginx/JanVaani/default.conf.template
COPY docker/configure-nginx.sh /docker-entrypoint.d/30-configure-nginx.sh
COPY docker/security-headers.sh /docker-entrypoint.d/40-security-headers.sh
# strip Windows line endings (a checkout on Windows may add them), make the start scripts executable
RUN sed -i 's/\r$//' /docker-entrypoint.d/30-configure-nginx.sh /docker-entrypoint.d/40-security-headers.sh \
    && chmod +x /docker-entrypoint.d/30-configure-nginx.sh /docker-entrypoint.d/40-security-headers.sh \
    && mkdir -p /etc/nginx/snippets \
    && rm -f /etc/nginx/conf.d/default.conf
COPY --from=build /app/dist /usr/share/nginx/html
EXPOSE 80
