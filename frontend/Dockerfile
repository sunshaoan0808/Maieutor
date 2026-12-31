FROM node:24-slim AS build

WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci
COPY . .
ARG MNEMOX_REVISION=unknown
RUN npm run build && node scripts/write-build-manifest.mjs --output /app/mnemox-build-manifest.json

FROM nginx:alpine
ARG MNEMOX_REVISION=unknown
LABEL org.opencontainers.image.revision=$MNEMOX_REVISION
RUN rm -rf /usr/share/nginx/html && mkdir -p /usr/share/nginx/html
COPY --from=build /app/dist /usr/share/nginx/html
RUN chmod -R a+rX /usr/share/nginx/html
COPY --from=build /app/mnemox-build-manifest.json /etc/mnemox-build-manifest.json
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY security-headers.inc /etc/nginx/security-headers.inc
EXPOSE 80
CMD ["nginx", "-g", "daemon off;"]
