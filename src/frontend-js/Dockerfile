FROM node:22-alpine

WORKDIR /app

# Only the manifests, so a source edit does not reinstall the dependencies
COPY package.json package-lock.json* ./
RUN npm install

COPY . .

EXPOSE 5173
CMD ["npm", "run", "dev"]
