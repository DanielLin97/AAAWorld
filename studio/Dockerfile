FROM node:22-bookworm-slim
ENV PLAYWRIGHT_BROWSERS_PATH=/opt/browsers
RUN apt-get update && apt-get install -y --no-install-recommends python3 python3-venv ca-certificates && rm -rf /var/lib/apt/lists/*
RUN python3 -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"
WORKDIR /app
COPY generation/requirements.txt /app/generation/requirements.txt
RUN pip install --no-cache-dir -r generation/requirements.txt
COPY scoring/auto_engine/package*.json /app/scoring/auto_engine/
RUN cd scoring/auto_engine && npm install --omit=dev --no-audit --no-fund && npx playwright install --with-deps chromium && npm cache clean --force
RUN npm install -g @openai/codex@0.149.0 && npm cache clean --force
RUN apt-get update && apt-get install -y --no-install-recommends libatomic1 && rm -rf /var/lib/apt/lists/*
ENV HOME=/tmp CODEX_HOME=/tmp/codex
RUN ln -s "$(cd scoring/auto_engine && node -e 'console.log(require("playwright").chromium.executablePath())')" /usr/local/bin/aaaworld-chromium
ENV AAAWORLD_CHROMIUM=/usr/local/bin/aaaworld-chromium
COPY prompts/ prompts/
COPY generation/ generation/
COPY scoring/auto.py scoring/auto.py
COPY scoring/auto_engine/ scoring/auto_engine/
COPY studio/worker.sh /app/studio-worker.sh
ENTRYPOINT ["sh", "/app/studio-worker.sh"]
