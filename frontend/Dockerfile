# Этап 1: сборка Angular. Если registry.npmjs.org недоступен из Docker (часть корпоративных сетей) —
# соберите локально `npm ci && npm run build` и используйте Dockerfile.prebuilt (см. README, «Если npm блокируется»).
FROM node:20-alpine AS build
WORKDIR /app
COPY package.json package-lock.json* ./
RUN npm install --no-audit --no-fund
COPY . .
RUN npm run build

# Этап 2: статика + прокси /api на backend
FROM nginx:1.27-alpine
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /app/dist/promtech-shift-ui/browser/ /usr/share/nginx/html/
EXPOSE 80
