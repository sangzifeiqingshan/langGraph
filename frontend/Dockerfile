# frontend/Dockerfile — 单文件静态站，无构建步骤（避免引入 node 工具链）
FROM nginx:1.27-alpine
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY index.html /usr/share/nginx/html/index.html
EXPOSE 80
