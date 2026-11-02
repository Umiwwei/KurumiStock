# 前端：构建静态文件，由 nginx 提供，并把 /backend/、/agent/ 反代到后端与 Agent（同源，不需要 CORS）
FROM node:22-slim AS build
WORKDIR /src
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --registry=https://registry.npmjs.org/ --replace-registry-host=always
COPY frontend/ ./
# 构建期写死的接口前缀：与 nginx.conf 的 location 对应
ENV VITE_APP_API_URL=/backend \
    VITE_AGENT_API_URL=/agent
RUN npm run build-only

FROM nginx:1.27-alpine
COPY deploy/app/nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /src/dist /usr/share/nginx/html
EXPOSE 80
